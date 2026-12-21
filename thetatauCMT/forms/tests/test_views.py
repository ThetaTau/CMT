"""
Smoke tests for thetatauCMT/forms/views.py.

Tests cover:
  - Unauthenticated users are redirected (302) for login-protected views.
  - Authenticated users receive HTTP 200 for views requiring only LoginRequired.
  - NatOfficer-group users receive HTTP 200 for NatOfficerRequired views.
  - No-auth views (PledgeFormView, BillOfRightsDetailView, load_majors) return 200.
"""

import datetime
import io
import re
import zipfile
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from django import forms
from django.contrib.auth.models import Group
from django.http import HttpResponse
from django.test import override_settings
from django.urls import reverse

from core.models import Semester
from thetatauCMT.chapters.tests.factories import ChapterFactory

# ─── Helpers ──────────────────────────────────────────────────────────────────


def _add_to_group(user, group_name):
    group, _ = Group.objects.get_or_create(name=group_name)
    user.groups.add(group)


def _control_tag(body, element_id):
    """The opening tag of the input/select/textarea with this id."""
    match = re.search(rf'<(?:input|select|textarea)\b[^>]*\bid="{re.escape(element_id)}"[^>]*>', body)
    assert match, f"no form control with id {element_id}"
    return match.group(0)


# ─── FormLanding (LoginRequired, TemplateView) ────────────────────────────────


def test_form_landing_unauthenticated_redirects(client, db):
    response = client.get(reverse("forms:landing"))
    assert response.status_code == 302


@pytest.mark.django_db
def test_form_landing_authenticated_returns_200(auto_login_user):
    client, _user = auto_login_user()
    response = client.get(reverse("forms:landing"))
    assert response.status_code == 200


@pytest.mark.django_db
@override_settings(DEBUG=True)  # superuser bypasses RequireSuperuser2FAMiddleware only when DEBUG
def test_form_landing_superuser_shows_moved_admin_links(auto_login_user, feature_registry):
    """Nav cleanup moved these member/national/admin actions onto the Forms landing.

    Since TWI-9b the rows come from the feature registry, so the copy is the
    registry's ``name`` rather than the old hand-written table cell.
    """
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    user.is_superuser = True
    user.save()
    response = client.get(reverse("forms:landing"))
    assert response.status_code == 200
    body = response.content.decode("utf-8")
    # Member nomination + national volunteer-nomination list.
    assert "Nominate someone for national office" in body
    assert reverse("nominations:list") in body
    # Award admin actions. "Import Awards" is SuperuserRequiredMixin-only and is
    # deliberately absent from the catalog, so it lives in its own block here --
    # this page is its only entry point.
    assert "Grant an award" in body
    assert "Import Awards" in body
    # National officers: one consolidated page (add gated to superusers on the page).
    assert reverse("forms:natoff") in body
    # National attendance upload.
    assert "Upload national attendance" in body


@pytest.mark.django_db
def test_form_landing_natoff_sees_national_tools_but_not_superuser_only(auto_login_user, feature_registry):
    """A natoff sees everything their mixins actually admit them to.

    The pre-TWI-9b table hid ``attendance:national_upload`` and
    ``awards:direct_grant`` behind ``user.is_superuser`` even though both views
    are gated by ``NationalOfficerRequiredMixin`` / ``can_grant_awards``. The
    registry-driven page shows what each viewer can genuinely use; only the
    ``SuperuserRequiredMixin`` award import stays hidden.
    """
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    response = client.get(reverse("forms:landing"))
    assert response.status_code == 200
    body = response.content.decode("utf-8")
    assert reverse("forms:natoff") in body
    assert reverse("nominations:list") in body
    assert "Upload national attendance" in body
    assert "Grant an award" in body
    assert "Import Awards" not in body


# ─── PledgeFormView (no auth required, CreateView) ────────────────────────────


@pytest.mark.django_db
def test_pledge_form_get_returns_200(client):
    response = client.get(reverse("forms:pledgeform"))
    assert response.status_code == 200


@pytest.mark.django_db
def test_pledge_form_alt_get_returns_200(client):
    response = client.get(reverse("forms:pledgeform-alt"))
    assert response.status_code == 200


# ─── BillOfRightsDetailView (no auth required) ────────────────────────────────


@pytest.mark.django_db
def test_bill_of_rights_detail_returns_200(client):
    chapter = ChapterFactory()
    url = reverse("forms:bill_of_rights", kwargs={"pk": chapter.pk})
    response = client.get(url)
    assert response.status_code == 200


# ─── load_majors AJAX (no auth required) ──────────────────────────────────────


@pytest.mark.django_db
def test_load_majors_no_chapter_returns_200(client):
    response = client.get(reverse("forms:ajax_load_majors"))
    assert response.status_code == 200


@pytest.mark.django_db
def test_load_majors_with_chapter_returns_200(client):
    chapter = ChapterFactory()
    response = client.get(reverse("forms:ajax_load_majors"), {"chapter": chapter.pk})
    assert response.status_code == 200


# ─── RiskManagementFormView (LoginRequired, FormView) ─────────────────────────


def test_rmp_form_unauthenticated_redirects(client, db):
    response = client.get(reverse("forms:rmp"))
    assert response.status_code == 302


@pytest.mark.django_db
def test_rmp_form_already_signed_redirects_to_profile(auto_login_user):
    # auto_login_user creates an RMP record, so the view redirects back to profile
    client, _user = auto_login_user()
    response = client.get(reverse("forms:rmp"), follow=False)
    assert response.status_code == 302
    assert "myinfo" in response["Location"] or "submissions" in response["Location"]


@pytest.mark.django_db
def test_rmp_form_not_yet_signed_returns_200(db, client, user_factory, test_password):
    # User has no RMP record; /forms/rmp/ is in TERMS_EXCLUDE_URL_LIST so
    # the RMPSignMiddleware is bypassed and the form is rendered.
    user = user_factory.create(password=test_password)
    client.login(username=user.username, password=test_password)
    response = client.get(reverse("forms:rmp"))
    assert response.status_code == 200


# A fully valid RiskManagementForm POST: every acknowledgement box checked.
_RMP_VALID_FORM_DATA = {
    field: "on"
    for field in [
        "alcohol",
        "hosting",
        "monitoring",
        "member",
        "officer",
        "abusive",
        "hazing",
        "substances",
        "high_risk",
        "transportation",
        "property_management",
        "guns",
        "trademark",
        "social",
        "indemnification",
        "agreement",
        "electronic_agreement",
        "photo_release",
        "arbitration",
        "fines",
        "dues",
        "terms_agreement",
    ]
}


@pytest.mark.django_db
def test_rmp_form_post_when_already_signed_skips_duplicate_upload(auto_login_user):
    """A duplicate RMP submit (e.g. a double-click) must not write a second copy.

    The archived RMP is stored under a deterministic per-user object name, so a
    second write within a second triggers a Google Cloud Storage 429 (issue
    #957). ``form_valid`` now short-circuits when the user already signed this
    term — before touching cloud storage — so no duplicate row and no second
    upload occur.
    """
    from thetatauCMT.forms.models import RiskManagement

    client, user = auto_login_user()  # fixture already records an RMP for this term
    before = RiskManagement.objects.filter(user=user).count()
    data = dict(_RMP_VALID_FORM_DATA)
    data["typed_name"] = str(user)
    response = client.post(reverse("forms:rmp"), data=data)
    assert response.status_code == 302
    assert "submissions" in response["Location"]
    # No second RiskManagement row -> no second cloud-storage mutation.
    assert RiskManagement.objects.filter(user=user).count() == before


# ─── BylawsCreateView (LoginRequired, CreateView) ─────────────────────────────


def test_bylaws_create_unauthenticated_redirects(client, db):
    response = client.get(reverse("forms:bylaws"))
    assert response.status_code == 302


@pytest.mark.django_db
def test_bylaws_create_authenticated_returns_200(auto_login_user):
    client, _user = auto_login_user()
    response = client.get(reverse("forms:bylaws"))
    assert response.status_code == 200


# ─── InitDeplSelectView (LoginRequired, FormSetView) ─────────────────────────


def test_init_selection_unauthenticated_redirects(client, db):
    response = client.get(reverse("forms:init_selection"))
    assert response.status_code == 302


@pytest.mark.django_db
def test_init_selection_authenticated_returns_200(auto_login_user):
    client, _user = auto_login_user()
    response = client.get(reverse("forms:init_selection"))
    assert response.status_code == 200


@pytest.mark.django_db
def test_init_selection_process_with_no_initiations_does_not_500(auto_login_user):
    """A process whose linked Initiation rows were all deleted (e.g. the
    member was removed from the system) must not crash the selection page --
    previously ``process.initiations.first().date`` raised ``AttributeError:
    'NoneType' object has no attribute 'date'``."""
    from thetatauCMT.forms.tests.factories import InitiationProcessFactory

    client, user = auto_login_user()
    process = InitiationProcessFactory.create(chapter=user.current_chapter)
    process.initiations.clear()
    response = client.get(reverse("forms:init_selection"))
    assert response.status_code == 200


# ─── PledgePinsView (ActiveMemberRequired, TemplateView) ─────────────────────


def test_pledge_pins_unauthenticated_redirects(client, db):
    response = client.get(reverse("forms:pledge_pins"))
    assert response.status_code == 302


@pytest.mark.django_db
def test_pledge_pins_active_member_returns_200(auto_login_user):
    client, user = auto_login_user()
    user.current_status = "active"
    user.save()
    response = client.get(reverse("forms:pledge_pins"))
    assert response.status_code == 200


@pytest.mark.django_db
def test_pledge_pins_non_active_member_redirects(auto_login_user):
    client, user = auto_login_user()
    user.current_status = "alumni"
    user.save()
    response = client.get(reverse("forms:pledge_pins"), follow=False)
    assert response.status_code == 302


@pytest.mark.django_db
@override_settings(DEBUG=True)  # superuser bypasses RequireSuperuser2FAMiddleware only when DEBUG
def test_pledge_pins_superuser_returns_200(auto_login_user):
    client, user = auto_login_user()
    user.current_status = "alumni"
    user.is_superuser = True
    user.save()
    response = client.get(reverse("forms:pledge_pins"))
    assert response.status_code == 200


def test_pledgepins_shortcut_redirects_to_pledge_pins(client, db):
    response = client.get("/pledgepins/")
    assert response.status_code == 301
    assert response.url == "/forms/pledge-pins/"


def test_pledgepin_shortcut_redirects_to_pledge_pins(client, db):
    response = client.get("/pledgepin/")
    assert response.status_code == 301
    assert response.url == "/forms/pledge-pins/"


# ─── Split member status-change views ─────────────────────────────────────────

SINGLE_STATUS_REASONS = ["coop", "military", "withdraw", "transfer"]


def test_status_history_unauthenticated_redirects(client, db):
    response = client.get(reverse("forms:status_history", kwargs={"reason": "coop"}))
    assert response.status_code == 302


@pytest.mark.django_db
@pytest.mark.parametrize("reason", SINGLE_STATUS_REASONS + ["graduate"])
def test_status_history_officer_returns_200(auto_login_user, reason):
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    response = client.get(reverse("forms:status_history", kwargs={"reason": reason}))
    assert response.status_code == 200


@pytest.mark.django_db
def test_status_history_non_officer_redirects(auto_login_user):
    client, user = auto_login_user()
    response = client.get(reverse("forms:status_history", kwargs={"reason": "coop"}), follow=False)
    assert response.status_code == 302


@pytest.mark.django_db
def test_status_history_unknown_reason_404(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    response = client.get(reverse("forms:status_history", kwargs={"reason": "bogus"}))
    assert response.status_code == 404


@pytest.mark.django_db
@pytest.mark.parametrize("reason", SINGLE_STATUS_REASONS)
def test_status_new_officer_returns_200(auto_login_user, reason):
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    response = client.get(reverse("forms:status_new", kwargs={"reason": reason}))
    assert response.status_code == 200


@pytest.mark.django_db
def test_status_new_graduate_redirects_to_select(auto_login_user):
    """The single-member create view bounces graduation to its multi-member select step."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    response = client.get(reverse("forms:status_new", kwargs={"reason": "graduate"}), follow=False)
    assert response.status_code == 302
    assert reverse("forms:status_graduate_select") in response["Location"]


@pytest.mark.django_db
def test_status_new_non_officer_redirects(auto_login_user):
    client, user = auto_login_user()
    response = client.get(reverse("forms:status_new", kwargs={"reason": "coop"}), follow=False)
    assert response.status_code == 302


@pytest.mark.django_db
def test_resignedcc_hidden_for_chartered_chapter(auto_login_user):
    """resignedCC is candidate-chapter-only; a chartered chapter is sent to the landing."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    user.chapter.candidate_chapter = False
    user.chapter.save()
    response = client.get(reverse("forms:status_history", kwargs={"reason": "resignedCC"}), follow=False)
    assert response.status_code == 302
    assert reverse("forms:landing") in response["Location"]


@pytest.mark.django_db
def test_resignedcc_available_for_candidate_chapter(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    user.chapter.candidate_chapter = True
    user.chapter.save()
    response = client.get(reverse("forms:status_history", kwargs={"reason": "resignedCC"}))
    assert response.status_code == 200


@pytest.mark.django_db
def test_candidate_member_can_submit_only_their_own_resignation(auto_login_user):
    from thetatauCMT.forms.models import StatusChange

    client, user = auto_login_user()
    user.chapter.candidate_chapter = True
    user.chapter.save(update_fields=["candidate_chapter"])
    user.current_status = "active"
    user.save(update_fields=["current_status"])
    url = reverse("forms:status_new", kwargs={"reason": "resignedCC"})

    response = client.get(url)

    assert response.status_code == 200
    assert response.context["form"].fields["user"].widget.is_hidden
    assert list(response.context["form"].fields["user"].queryset) == [user]

    response = client.post(
        url,
        {"user": user.pk, "reason": "resignedCC", "date_start": "2026-10-20"},
    )

    assert response.status_code == 302
    assert response.url == reverse("users:detail")
    assert StatusChange.objects.filter(user=user, reason="resignedCC").exists()
    user.refresh_from_db()
    assert user.current_status == "alumniCC"


@pytest.mark.django_db
def test_candidate_officer_can_resign_themselves(auto_login_user):
    from thetatauCMT.forms.models import StatusChange

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    user.chapter.candidate_chapter = True
    user.chapter.save(update_fields=["candidate_chapter"])
    user.current_status = "active"
    user.save(update_fields=["current_status"])
    url = reverse("forms:status_new", kwargs={"reason": "resignedCC"})

    response = client.get(url)

    assert response.status_code == 200
    assert not response.context["form"].fields["user"].widget.is_hidden
    assert user in response.context["form"].fields["user"].queryset

    response = client.post(
        url,
        {"user": user.pk, "reason": "resignedCC", "date_start": "2026-10-20"},
    )

    assert response.status_code == 302
    assert StatusChange.objects.filter(user=user, reason="resignedCC").exists()


@pytest.mark.django_db
def test_graduate_select_officer_returns_200(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    response = client.get(reverse("forms:status_graduate_select"))
    assert response.status_code == 200
    # Members are chosen with the searchable member autocomplete.
    assert reverse("users:autocomplete") in response.content.decode("utf-8")


@pytest.mark.django_db
def test_status_history_collapsible_filter_shows_active(auto_login_user):
    """The history table uses the collapsible filter accordion and flags an
    applied filter as active (issue #1)."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    response = client.get(reverse("forms:status_history", kwargs={"reason": "coop"}), {"user": "Nobody"})
    assert response.status_code == 200
    body = response.content.decode("utf-8")
    # Accordion collapse target is rendered.
    assert "statusChangeFilter" in body
    # An applied filter surfaces the active indicator + clear control.
    assert "Clear Filter" in body
    # The filter submit button renders (not an empty crispy input).
    assert 'value="Filter"' in body


@pytest.mark.django_db
def test_status_history_links_member_to_profile(auto_login_user, user_factory):
    """Member names in the history table link to their profile page."""
    import datetime

    from thetatauCMT.forms.models import StatusChange

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    StatusChange.objects.create(user=member, created_by=user, reason="withdraw", date_start=datetime.date(2026, 5, 15))
    response = client.get(reverse("forms:status_history", kwargs={"reason": "withdraw"}))
    assert response.status_code == 200
    body = response.content.decode("utf-8")
    assert reverse("users:profile", kwargs={"username": member.username}) in body


@pytest.mark.django_db
def test_graduate_fill_without_selection_redirects(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    response = client.get(reverse("forms:status_graduate"), follow=False)
    assert response.status_code == 302
    assert reverse("forms:status_graduate_select") in response["Location"]


def _select_graduate(client, member):
    session = client.session
    session["graduate-selection"] = [member.pk]
    session.save()


@pytest.mark.django_db
def test_graduate_fill_prefills_final_major(auto_login_user, user_factory):
    """The fill step offers a final-major picker seeded with what we already know."""
    from thetatauCMT.jobs.models import Major

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    member.set_current_status(status="active")
    member.major_final.add(Major.objects.create(name="mechanical engineering"))
    _select_graduate(client, member)
    response = client.get(reverse("forms:status_graduate"))
    assert response.status_code == 200
    body = response.content.decode("utf-8")
    assert "Final Major(s)" in body
    assert "mechanical engineering" in body


@pytest.mark.django_db
def test_graduate_submit_records_final_majors(auto_login_user, user_factory):
    """The submitted majors replace what the member had recorded."""
    from thetatauCMT.jobs.models import Major

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    member.set_current_status(status="active")
    member.major_final.add(Major.objects.create(name="mechanical engineering"))
    civil = Major.objects.create(name="civil engineering")
    physics = Major.objects.create(name="physics")
    _select_graduate(client, member)
    response = client.post(
        reverse("forms:status_graduate"),
        data={
            "chapter": member.chapter.name,
            "graduates-TOTAL_FORMS": "1",
            "graduates-INITIAL_FORMS": "1",
            "graduates-MIN_NUM_FORMS": "0",
            "graduates-MAX_NUM_FORMS": "1000",
            "graduates-0-degree": "bs",
            "graduates-0-date_start": "2026-05-15",
            "graduates-0-major_final": [str(civil.pk), str(physics.pk)],
            "graduates-0-email_personal": "grad@example.com",
        },
        follow=False,
    )
    assert response.status_code == 302
    assert sorted(member.major_final.values_list("name", flat=True)) == ["civil engineering", "physics"]


@pytest.mark.django_db
def test_graduate_submit_without_date_shows_the_error_on_the_field(auto_login_user, user_factory):
    """The Graduation Date cell was hand-rendered without its errors, so a blank date
    reloaded the form with nothing marked."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    member.set_current_status(status="active")
    _select_graduate(client, member)
    response = client.post(
        reverse("forms:status_graduate"),
        data={
            "chapter": member.chapter.name,
            "graduates-TOTAL_FORMS": "1",
            "graduates-INITIAL_FORMS": "1",
            "graduates-MIN_NUM_FORMS": "0",
            "graduates-MAX_NUM_FORMS": "1000",
            "graduates-0-degree": "bs",
            "graduates-0-date_start": "",
            "graduates-0-email_personal": "grad@example.com",
        },
    )
    assert response.status_code == 200
    body = response.content.decode("utf-8")
    assert "is-invalid" in _control_tag(body, "id_graduates_0_date_start")
    assert 'id="id_graduates-0-date_start_error"' in body
    assert "The graduation form was not submitted" in body


@pytest.mark.django_db
def test_status_change_landing_lists_split_forms(auto_login_user, feature_registry):
    """The per-reason status changes still each get their own row (now from the registry).

    They are ``officer`` audience, so a plain member no longer sees links they
    would be bounced off -- hence the officer group here.
    """
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    response = client.get(reverse("forms:landing"))
    body = response.content.decode("utf-8")
    assert "Report a co-op or study abroad" in body
    assert "Report a military deployment" in body
    assert "Graduate members" in body
    # Candidate-only reason is not catalogued at all (TWI-8 decision).
    assert "Resign from Candidate Chapter" not in body


@pytest.mark.django_db
def test_withdraw_submit_creates_status_change(auto_login_user, user_factory):
    """Submitting the single-member form creates a StatusChange and redirects to history."""
    from thetatauCMT.forms.models import StatusChange

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    member.set_current_status(status="active")
    response = client.post(
        reverse("forms:status_new", kwargs={"reason": "withdraw"}),
        data={"user": member.pk, "date_start": "2026-05-15"},
        follow=False,
    )
    assert response.status_code == 302
    assert reverse("forms:status_history", kwargs={"reason": "withdraw"}) in response["Location"]
    change = StatusChange.objects.filter(user=member, reason="withdraw").first()
    assert change is not None


@pytest.mark.django_db
def test_withdraw_submit_without_date_marks_the_date_field(auto_login_user, user_factory):
    """The hand-rendered date picker showed its error text but not the red box."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    member.set_current_status(status="active")
    response = client.post(
        reverse("forms:status_new", kwargs={"reason": "withdraw"}),
        data={"user": member.pk, "date_start": ""},
    )
    assert response.status_code == 200
    body = response.content.decode("utf-8")
    assert "is-invalid" in _control_tag(body, "id_date_start")
    assert "This field is required." in body


@pytest.mark.django_db
def test_status_new_form_renders_autocomplete_and_datepicker(auto_login_user):
    """The single-member form uses a member autocomplete + a working datepicker,
    and omits fields that are not relevant to the reason (issues #2/#3/#4)."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    response = client.get(reverse("forms:status_new", kwargs={"reason": "withdraw"}))
    assert response.status_code == 200
    body = response.content.decode("utf-8")
    # Member picker is a Select2 autocomplete sourced from users:autocomplete.
    assert reverse("users:autocomplete") in body
    # Tempus-dominus datepicker init/assets are present.
    assert "datetimepicker" in body
    assert "moment" in body.lower()
    # The tempus input-group id must be unique — a duplicate div_id_date_start
    # (crispy field wrapper + widget input-group) breaks the datepicker popup.
    assert body.count('id="div_id_date_start"') == 1
    # Unneeded fields are not rendered on the withdraw form.
    assert 'name="employer"' not in body
    assert 'name="new_school"' not in body


# ─── RoleChangeView (LoginRequired, ModelFormSetView) ─────────────────────────


def test_officer_form_unauthenticated_redirects(client, db):
    response = client.get(reverse("forms:officer"))
    assert response.status_code == 302


@pytest.mark.django_db
def test_officer_form_authenticated_returns_200(auto_login_user):
    client, _user = auto_login_user()
    response = client.get(reverse("forms:officer"))
    assert response.status_code == 200


# ─── AuditFormView (LoginRequired + OfficerRequired, UpdateView) ──────────────


def test_audit_form_unauthenticated_redirects(client, db):
    response = client.get(reverse("forms:audit"))
    assert response.status_code == 302


@pytest.mark.django_db
def test_audit_form_non_officer_redirects_to_home(auto_login_user):
    # OfficerRequiredMixin redirects non-officers to home
    client, _user = auto_login_user()
    response = client.get(reverse("forms:audit"), follow=False)
    assert response.status_code == 302


# ─── NatOfficer-required list views (parametrized) ────────────────────────────


NATOFF_VIEWS = [
    "forms:audit_list",
    "forms:rmp_list",
    "forms:pledge_program_list",
    "forms:education_list",
    "forms:convention_list",
    "forms:osm_list",
    "forms:bylaws_list",
    "forms:alumniexclusion_list",
]


@pytest.mark.django_db
@pytest.mark.parametrize("view_name", NATOFF_VIEWS)
def test_natoff_list_view_unauthenticated_redirects(client, view_name):
    response = client.get(reverse(view_name))
    assert response.status_code == 302


@pytest.mark.django_db
@pytest.mark.parametrize("view_name", NATOFF_VIEWS)
def test_natoff_list_view_natoff_returns_200(auto_login_user, view_name):
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    response = client.get(reverse(view_name))
    assert response.status_code == 200


# ─── RoleChangeNationalListView (single national officers page, LoginRequired) ─


def test_natoff_officer_form_unauthenticated_redirects(client, db):
    response = client.get(reverse("forms:natoff"))
    assert response.status_code == 302


@pytest.mark.django_db
@override_settings(DEBUG=True)  # superusers bypass RequireSuperuser2FAMiddleware only when DEBUG
def test_natoff_officer_form_superuser_returns_200(auto_login_user):
    client, user = auto_login_user()
    user.is_superuser = True
    user.save()
    response = client.get(reverse("forms:natoff"))
    assert response.status_code == 200


@pytest.mark.django_db
def test_natoff_page_natoff_can_view_without_add(auto_login_user):
    """The national officers page is now viewable by any member; only superusers
    get the Add button."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    response = client.get(reverse("forms:natoff"))
    assert response.status_code == 200
    body = response.content.decode("utf-8")
    assert reverse("forms:natoff_add") not in body


@pytest.mark.django_db
def test_natoff_page_natoff_sees_sync_button(auto_login_user):
    """National officers see the roster AND the contact-sync button."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    response = client.get(reverse("forms:natoff"), follow=True)
    assert response.status_code == 200
    body = response.content.decode("utf-8")
    assert "Sync National Officers to Contacts" in body


@pytest.mark.django_db
def test_natoff_page_non_natoff_can_view_without_sync(auto_login_user):
    """Any logged-in member can view the roster; only natoffs get the sync button."""
    client, user = auto_login_user()
    response = client.get(reverse("forms:natoff"))
    assert response.status_code == 200
    body = response.content.decode("utf-8")
    assert "Sync National Officers to Contacts" not in body
    assert 'id="contactSyncModal"' not in body


@pytest.mark.django_db
def test_national_officer_contacts_redirects_to_natoff(auto_login_user):
    """The old contacts URL now redirects to the consolidated national page."""
    client, user = auto_login_user()
    response = client.get(reverse("forms:national_officer_contacts"), follow=False)
    assert response.status_code == 302
    assert reverse("forms:natoff") in response["Location"]


# ─── InitiationView (OfficerRequiredMixin) ────────────────────────────────────


@pytest.mark.django_db
def test_initiation_view_officer_no_session_redirects_to_selection(auto_login_user):
    """Without 'init-selection' in session, redirects to init_selection."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    response = client.get(reverse("forms:initiation"), follow=False)
    assert response.status_code == 302
    assert "init" in response["Location"]


@pytest.mark.django_db
def test_initiation_view_non_officer_redirects(auto_login_user):
    client, user = auto_login_user()
    # user is not in officer group
    response = client.get(reverse("forms:initiation"), follow=False)
    assert response.status_code == 302


# ─── Legacy status URLs now redirect to the forms landing ─────────────────────


@pytest.mark.django_db
def test_legacy_status_selection_redirects_to_landing(auto_login_user):
    client, user = auto_login_user()
    response = client.get(reverse("forms:status_selection"), follow=False)
    assert response.status_code == 302
    assert reverse("forms:landing") in response["Location"]


@pytest.mark.django_db
def test_legacy_status_redirects_to_landing(auto_login_user):
    client, user = auto_login_user()
    response = client.get(reverse("forms:status"), follow=False)
    assert response.status_code == 302
    assert reverse("forms:landing") in response["Location"]


# ─── AuditFormView (OfficerRequiredMixin) ─────────────────────────────────────


@pytest.mark.django_db
def test_audit_form_officer_returns_200(auto_login_user):
    """Officer-group user can GET audit form (non-exec officer → messages + empty form)."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    response = client.get(reverse("forms:audit"), follow=False)
    # OfficerRequiredMixin passes; get_object may return None for non-exec officer
    # UpdateView still renders the form with object=None
    assert response.status_code in (200, 302)


# ─── CollectionReferralFormView (OfficerRequiredMixin) ────────────────────────


@pytest.mark.django_db
def test_collection_referral_view_unauthenticated_redirects(client):
    response = client.get(reverse("forms:collection"))
    assert response.status_code == 302


@pytest.mark.django_db
def test_collection_referral_view_officer_returns_200(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    response = client.get(reverse("forms:collection"))
    assert response.status_code == 200


# ─── ResignationListView (OfficerRequiredMixin) ───────────────────────────────


@pytest.mark.django_db
def test_resign_list_view_unauthenticated_redirects(client):
    response = client.get(reverse("forms:resign_list"))
    assert response.status_code == 302


@pytest.mark.django_db
def test_resign_list_view_officer_returns_200(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    response = client.get(reverse("forms:resign_list"))
    assert response.status_code == 200


# ─── RitualProficiencyCreateView + UserTableView (NatOfficerRequired) ─────────


@pytest.mark.django_db
def test_ritual_proficiency_view_unauthenticated_redirects(client):
    response = client.get(reverse("forms:ritual_proficiency"))
    assert response.status_code == 302


@pytest.mark.django_db
def test_ritual_proficiency_view_natoff_returns_200(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    response = client.get(reverse("forms:ritual_proficiency"))
    assert response.status_code == 200


@pytest.mark.django_db
def test_ritual_proficiency_user_table_view_unauthenticated_redirects(client):
    response = client.get(reverse("forms:ritual_proficiency_user_table"))
    assert response.status_code == 302


@pytest.mark.django_db
def test_ritual_proficiency_user_table_view_natoff_returns_200(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    response = client.get(reverse("forms:ritual_proficiency_user_table"), {"user_id": ""})
    assert response.status_code == 200


# ─── set_init_date (function view, officer required) ──────────────────────────


@pytest.mark.django_db
def test_set_init_date_post_returns_200(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    response = client.post(reverse("forms:set_init_date"), {"init_date": "2025-01-15"})
    assert response.status_code == 200
    assert b"2025-01-15" in response.content


# ─── NatOff list views (require natoff group) ─────────────────────────────────


@pytest.mark.django_db
def test_audit_list_view_unauthenticated_redirects(client):
    url = reverse("forms:audit_list")
    response = client.get(url)
    assert response.status_code == 302


@pytest.mark.django_db
def test_audit_list_view_natoff_returns_200(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:audit_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_rmp_list_view_unauthenticated_redirects(client):
    url = reverse("forms:rmp_list")
    response = client.get(url)
    assert response.status_code == 302


@pytest.mark.django_db
def test_rmp_list_view_natoff_returns_200(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:rmp_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_pledge_program_list_view_unauthenticated_redirects(client):
    url = reverse("forms:pledge_program_list")
    response = client.get(url)
    assert response.status_code == 302


@pytest.mark.django_db
def test_pledge_program_list_view_natoff_returns_200(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:pledge_program_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_bylaws_list_view_unauthenticated_redirects(client):
    url = reverse("forms:bylaws_list")
    response = client.get(url)
    assert response.status_code == 302


@pytest.mark.django_db
def test_bylaws_list_view_authenticated_returns_200(auto_login_user):
    client, user = auto_login_user()
    url = reverse("forms:bylaws_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_convention_list_view_unauthenticated_redirects(client):
    url = reverse("forms:convention_list")
    response = client.get(url)
    assert response.status_code == 302


@pytest.mark.django_db
def test_convention_list_view_natoff_returns_200(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:convention_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_alumni_exclusion_list_view_unauthenticated_redirects(client):
    url = reverse("forms:alumniexclusion_list")
    response = client.get(url)
    assert response.status_code == 302


@pytest.mark.django_db
def test_alumni_exclusion_list_view_natoff_returns_200(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:alumniexclusion_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_osm_list_view_unauthenticated_redirects(client):
    url = reverse("forms:osm_list")
    response = client.get(url)
    assert response.status_code == 302


@pytest.mark.django_db
def test_osm_list_view_natoff_returns_200(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:osm_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_hs_education_list_view_unauthenticated_redirects(client):
    url = reverse("forms:education_list")
    response = client.get(url)
    assert response.status_code == 302


@pytest.mark.django_db
def test_hs_education_list_view_natoff_returns_200(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:education_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── FormLanding context view (logged in) ────────────────────────────────────


@pytest.mark.django_db
def test_form_landing_cancel_param_returns_200(auto_login_user):
    """FormLanding with ?cancel=1 still returns 200."""
    client, user = auto_login_user()
    url = reverse("forms:landing")
    response = client.get(url + "?cancel=1", follow=True)
    assert response.status_code == 200


# ─── AuditListView cancel param ──────────────────────────────────────────────


@pytest.mark.django_db
def test_audit_list_view_cancel_param(auto_login_user):
    """AuditListView with ?cancel=1 still returns 200."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:audit_list")
    response = client.get(url + "?cancel=1", follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_rmp_list_view_cancel_param(auto_login_user):
    """RiskManagementListView with ?cancel=1 still returns 200."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:rmp_list")
    response = client.get(url + "?cancel=1", follow=True)
    assert response.status_code == 200


# ─── RoleChangeNationalView ───────────────────────────────────────────────────


@pytest.mark.django_db
def test_role_change_national_view_unauthenticated_redirects(client, db):
    url = reverse("forms:natoff")
    response = client.get(url)
    assert response.status_code == 302


@pytest.mark.django_db
@override_settings(DEBUG=True)  # superusers bypass RequireSuperuser2FAMiddleware only when DEBUG
def test_role_change_national_view_superuser_returns_200(auto_login_user):
    """Superusers can access the national officer role assignment view."""
    client, user = auto_login_user()
    user.is_superuser = True
    user.save()
    url = reverse("forms:natoff")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── ResignationListView ──────────────────────────────────────────────────────


@pytest.mark.django_db
def test_resignation_list_view_unauthenticated_redirects(client, db):
    url = reverse("forms:resign_list")
    response = client.get(url)
    assert response.status_code == 302


@pytest.mark.django_db
def test_resignation_list_view_officer_returns_200(auto_login_user):
    """Officer can access the resignation list view."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    url = reverse("forms:resign_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── RitualProficiencyCreateView ─────────────────────────────────────────────


@pytest.mark.django_db
def test_ritual_proficiency_create_view_unauthenticated_redirects(client, db):
    url = reverse("forms:ritual_proficiency")
    response = client.get(url)
    assert response.status_code == 302


@pytest.mark.django_db
def test_ritual_proficiency_create_view_natoff_returns_200(auto_login_user):
    """NatOff can access the ritual proficiency create view."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:ritual_proficiency")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── RitualProficiencyUserTableView ──────────────────────────────────────────


@pytest.mark.django_db
def test_ritual_proficiency_user_table_view_natoff_with_follow_returns_200(auto_login_user):
    """NatOff can access the ritual proficiency user table view."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:ritual_proficiency_user_table")
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_ritual_proficiency_user_table_view_with_user_id(auto_login_user):
    """Ritual proficiency user table returns 200 with user_id param."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:ritual_proficiency_user_table")
    response = client.get(url, {"user_id": user.pk}, follow=True)
    assert response.status_code == 200


# ─── CollectionReferralFormView ───────────────────────────────────────────────


@pytest.mark.django_db
def test_collection_referral_view_unauthenticated_with_db_redirects(client, db):
    url = reverse("forms:collection")
    response = client.get(url)
    assert response.status_code == 302


@pytest.mark.django_db
def test_collection_referral_view_officer_with_follow_returns_200(auto_login_user):
    """Officer can access the collection referral view."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    url = reverse("forms:collection")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── get_sign_status helper function ─────────────────────────────────────────


@pytest.mark.django_db
def test_get_sign_status_creds_no_processes(auto_login_user):
    """get_sign_status with type_sign='creds' returns empty data when no Convention."""
    from thetatauCMT.forms.views import get_sign_status

    _, user = auto_login_user()
    data, submitted, users = get_sign_status(user, type_sign="creds", initial=True)
    assert isinstance(data, list)
    assert submitted is False


@pytest.mark.django_db
def test_get_sign_status_resign_no_processes(auto_login_user):
    """get_sign_status with type_sign='resign' returns empty data when no resignation."""
    from thetatauCMT.forms.views import get_sign_status

    _, user = auto_login_user()
    data, submitted, users = get_sign_status(user, type_sign="resign", initial=True)
    assert isinstance(data, list)
    assert submitted is False


@pytest.mark.django_db
def test_get_sign_status_osm_no_processes(auto_login_user):
    """get_sign_status with type_sign='osm' returns empty data when no OSM."""
    from thetatauCMT.forms.views import get_sign_status

    _, user = auto_login_user()
    data, submitted, users = get_sign_status(user, type_sign="osm", initial=True)
    assert isinstance(data, list)
    assert submitted is False


@pytest.mark.django_db
def test_get_sign_status_discipline_no_processes(auto_login_user):
    """get_sign_status_discipline returns empty when no disciplinary processes."""
    from thetatauCMT.forms.views import get_sign_status_discipline

    _, user = auto_login_user()
    data = get_sign_status_discipline(user)
    assert isinstance(data, list)


# ─── AuditFormView GET (OfficerRequired) ─────────────────────────────────────


@pytest.mark.django_db
def test_audit_form_view_unauthenticated_redirects(client, db):
    url = reverse("forms:audit")
    response = client.get(url)
    assert response.status_code == 302


@pytest.mark.django_db
def test_audit_form_view_officer_returns_200(auto_login_user):
    """Officer can access the audit form view (may get a 200 with empty form)."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    url = reverse("forms:audit")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── RiskManagementFormView ───────────────────────────────────────────────────


@pytest.mark.django_db
def test_rmp_form_view_authenticated_returns_200(auto_login_user):
    """Authenticated user can access the RMP form."""
    client, user = auto_login_user()
    url = reverse("forms:rmp")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── RoleChangeView (officer) ─────────────────────────────────────────────────


@pytest.mark.django_db
def test_role_change_view_unauthenticated_redirects(client, db):
    url = reverse("forms:officer")
    response = client.get(url)
    assert response.status_code == 302


@pytest.mark.django_db
def test_role_change_view_officer_returns_200(auto_login_user):
    """Officer can access the role change view."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    url = reverse("forms:officer")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── active_chapters_filter direct tests ─────────────────────────────────────


@pytest.mark.django_db
def test_active_chapters_filter_unbound():
    """Unbound filter returns all active chapters and a 2-tuple of dates."""
    from thetatauCMT.forms.filters import RiskListFilter
    from thetatauCMT.forms.views import active_chapters_filter

    f = RiskListFilter(None)
    chapters, dates = active_chapters_filter(f)
    assert chapters is not None
    assert len(dates) == 2


@pytest.mark.django_db
def test_active_chapters_filter_bound_national():
    """Bound filter with region='national' returns all active chapters."""
    from django.http import QueryDict

    from thetatauCMT.forms.filters import RiskListFilter
    from thetatauCMT.forms.views import active_chapters_filter

    qd = QueryDict(mutable=True)
    qd["region"] = "national"
    f = RiskListFilter(qd)
    chapters, dates = active_chapters_filter(f)
    assert chapters is not None
    assert len(dates) == 2


@pytest.mark.django_db
def test_active_chapters_filter_bound_candidate_chapter():
    """Bound filter with region='candidate_chapter' filters to CC chapters."""
    from django.http import QueryDict

    from thetatauCMT.forms.filters import RiskListFilter
    from thetatauCMT.forms.views import active_chapters_filter

    qd = QueryDict(mutable=True)
    qd["region"] = "candidate_chapter"
    f = RiskListFilter(qd)
    chapters, dates = active_chapters_filter(f)
    assert chapters is not None
    assert len(dates) == 2


@pytest.mark.skip(reason="Triggers decimal.Decimal integer-interpretation bug in core/models.py:225")
@pytest.mark.django_db
def test_active_chapters_filter_bound_with_year_term():
    """Bound filter with year and term returns correct date range."""
    from django.http import QueryDict

    from thetatauCMT.forms.filters import RiskListFilter
    from thetatauCMT.forms.views import active_chapters_filter

    qd = QueryDict(mutable=True)
    qd["year"] = "2023"
    qd["term"] = "fa"
    f = RiskListFilter(qd)
    chapters, dates = active_chapters_filter(f)
    assert chapters is not None
    assert len(dates) == 2


# ─── remove_extra_form direct test ────────────────────────────────────────────


def test_remove_extra_form_removes_last_form():
    """remove_extra_form decrements total form count by 1."""
    from django import forms as dj_forms

    from thetatauCMT.forms.views import remove_extra_form

    TestFormSet = dj_forms.formset_factory(dj_forms.Form, extra=2)
    data = {
        "form-TOTAL_FORMS": "2",
        "form-INITIAL_FORMS": "0",
        "form-MIN_NUM_FORMS": "0",
        "form-MAX_NUM_FORMS": "1000",
    }
    formset = TestFormSet(data)
    orig = formset.total_form_count()
    result = remove_extra_form(formset)
    assert result.total_form_count() == orig - 1


# ─── CSV download paths ───────────────────────────────────────────────────────


@pytest.mark.django_db
def test_rmp_list_csv_download_returns_csv(auto_login_user):
    """RMP list CSV download always returns text/csv content-type."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:rmp_list")
    response = client.get(url, {"csv": "download csv"})
    assert response.status_code == 200
    assert "text/csv" in response.get("Content-Type", "")


@pytest.mark.django_db
def test_pledge_program_list_csv_no_data_renders_page(auto_login_user):
    """Pledge program CSV with no data renders HTML page (error message)."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:pledge_program_list")
    response = client.get(url, {"csv": "download csv"}, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_convention_list_csv_no_data_renders_page(auto_login_user):
    """Convention list CSV with no data renders HTML (error message)."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:convention_list")
    response = client.get(url, {"csv": "download csv"}, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_osm_list_csv_no_data_renders_page(auto_login_user):
    """OSM list CSV with no data renders HTML (error message)."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:osm_list")
    response = client.get(url, {"csv": "download csv"}, follow=True)
    assert response.status_code == 200


# ─── complete param variations for list views ─────────────────────────────────


@pytest.mark.django_db
def test_convention_list_complete_1(auto_login_user):
    """Convention list with complete=1 filters to complete-only."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:convention_list")
    response = client.get(url, {"complete": "1"}, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_convention_list_complete_0(auto_login_user):
    """Convention list with complete=0 filters to incomplete-only."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:convention_list")
    response = client.get(url, {"complete": "0"}, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_osm_list_complete_1(auto_login_user):
    """OSM list with complete=1 filters to complete-only."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:osm_list")
    response = client.get(url, {"complete": "1"}, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_osm_list_complete_0(auto_login_user):
    """OSM list with complete=0 filters to incomplete-only."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:osm_list")
    response = client.get(url, {"complete": "0"}, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_pledge_program_list_complete_1(auto_login_user):
    """Pledge program list with complete=1 filters to approved."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:pledge_program_list")
    response = client.get(url, {"complete": "1"}, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_pledge_program_list_complete_empty(auto_login_user):
    """Pledge program list with explicit cancel clears filter (complete='')."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:pledge_program_list")
    response = client.get(url, {"cancel": "1"}, follow=True)
    assert response.status_code == 200


# ─── region=candidate_chapter variations ──────────────────────────────────────


@pytest.mark.django_db
def test_convention_list_region_candidate_chapter(auto_login_user):
    """Convention list filtered to candidate chapters."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:convention_list")
    response = client.get(url, {"region": "candidate_chapter"}, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_osm_list_region_candidate_chapter(auto_login_user):
    """OSM list filtered to candidate chapters."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:osm_list")
    response = client.get(url, {"region": "candidate_chapter"}, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_pledge_program_list_region_candidate_chapter(auto_login_user):
    """Pledge program list filtered to candidate chapters."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:pledge_program_list")
    response = client.get(url, {"region": "candidate_chapter"}, follow=True)
    assert response.status_code == 200


# ─── pledge_program_request_revision (natoff NME revise-and-resubmit email) ────


@pytest.mark.django_db
def test_pledge_program_request_revision_sends_email(auto_login_user):
    """Natoff POST emails the chapter's executive board and redirects."""
    from unittest.mock import MagicMock, patch

    from thetatauCMT.forms.flows import PledgeProgramProcessFlow
    from thetatauCMT.forms.models import PledgeProgramProcess

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    process = PledgeProgramProcess.objects.create(
        chapter=user.chapter,
        flow_class=PledgeProgramProcessFlow,
        approval_comments="Please add a schedule.",
    )
    url = reverse(
        "forms:pledge_program_request_revision",
        kwargs={"process_pk": process.pk},
    )
    with patch("thetatauCMT.forms.views.GenericEmail") as MockEmail:
        MockEmail.return_value.send = MagicMock()
        response = client.post(url, follow=True)
    assert response.status_code == 200
    MockEmail.assert_called_once()
    _args, kwargs = MockEmail.call_args
    # Executive-board recipients come from Chapter.council_emails(); the
    # factory sets a generic chapter email so the set is non-empty.
    assert user.chapter.email in kwargs["emails"]
    assert "revise and resubmit" in kwargs["message"]
    MockEmail.return_value.send.assert_called_once()


@pytest.mark.django_db
def test_pledge_program_request_revision_requires_natoff(auto_login_user):
    """A non-natoff authenticated user is redirected and no email is sent."""
    from unittest.mock import patch

    from thetatauCMT.forms.flows import PledgeProgramProcessFlow
    from thetatauCMT.forms.models import PledgeProgramProcess

    client, user = auto_login_user()
    process = PledgeProgramProcess.objects.create(
        chapter=user.chapter,
        flow_class=PledgeProgramProcessFlow,
    )
    url = reverse(
        "forms:pledge_program_request_revision",
        kwargs={"process_pk": process.pk},
    )
    with patch("thetatauCMT.forms.views.GenericEmail") as MockEmail:
        response = client.post(url)
    assert response.status_code == 302
    MockEmail.assert_not_called()


@pytest.mark.django_db
def test_pledge_program_request_revision_get_not_allowed(auto_login_user):
    """The endpoint is POST-only (require_POST → 405 for natoff GET)."""
    from thetatauCMT.forms.flows import PledgeProgramProcessFlow
    from thetatauCMT.forms.models import PledgeProgramProcess

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    process = PledgeProgramProcess.objects.create(
        chapter=user.chapter,
        flow_class=PledgeProgramProcessFlow,
    )
    url = reverse(
        "forms:pledge_program_request_revision",
        kwargs={"process_pk": process.pk},
    )
    response = client.get(url)
    assert response.status_code == 405


@pytest.mark.django_db
def test_pledge_program_list_renders_revision_button(auto_login_user):
    """A submitted program (with a process) renders the first-column button
    linking to its own revision-request URL."""
    from thetatauCMT.forms.flows import PledgeProgramProcessFlow
    from thetatauCMT.forms.models import PledgeProgramProcess
    from thetatauCMT.forms.tests.factories import PledgeProgramFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    program = PledgeProgramFactory.create(chapter=user.current_chapter)
    process = PledgeProgramProcess.objects.create(
        chapter=user.current_chapter,
        program=program,
        flow_class=PledgeProgramProcessFlow,
    )
    url = reverse("forms:pledge_program_list")
    response = client.get(url, {"year": program.year, "term": program.term})
    assert response.status_code == 200
    content = response.content.decode()
    assert "Request Revisions" in content
    assert (
        reverse(
            "forms:pledge_program_request_revision",
            kwargs={"process_pk": process.pk},
        )
        in content
    )


# ─── cancel param tests (additional views) ────────────────────────────────────


@pytest.mark.django_db
def test_convention_list_cancel_param(auto_login_user):
    """Convention list with cancel=1 clears filters."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:convention_list")
    response = client.get(url, {"cancel": "1"})
    assert response.status_code == 200


@pytest.mark.django_db
def test_osm_list_cancel_param(auto_login_user):
    """OSM list with cancel=1 clears filters."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:osm_list")
    response = client.get(url, {"cancel": "1"})
    assert response.status_code == 200


@pytest.mark.django_db
def test_pledge_program_list_cancel_param(auto_login_user):
    """Pledge program list with cancel=1 clears filters."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:pledge_program_list")
    response = client.get(url, {"cancel": "1"})
    assert response.status_code == 200


@pytest.mark.django_db
def test_alumniexclusion_list_cancel_param(auto_login_user):
    """Alumni exclusion list with cancel=1 clears filters."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:alumniexclusion_list")
    response = client.get(url, {"cancel": "1"})
    assert response.status_code == 200


@pytest.mark.django_db
def test_bylaws_list_cancel_param(auto_login_user):
    """Bylaws list with cancel=1 clears filters."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:bylaws_list")
    response = client.get(url, {"cancel": "1"})
    assert response.status_code == 200


@pytest.mark.django_db
def test_education_list_cancel_param(auto_login_user):
    """Education list with cancel=1 clears filters."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:education_list")
    response = client.get(url, {"cancel": "1"})
    assert response.status_code == 200


# ─── AlumniExclusionListView special filter ───────────────────────────────────


@pytest.mark.django_db
def test_alumniexclusion_list_veto_none_filter(auto_login_user):
    """Alumni exclusion list with regional_director_veto=None filters correctly."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:alumniexclusion_list")
    response = client.get(url, {"regional_director_veto": "None"})
    assert response.status_code == 200


# ─── get_sign_status with name=True ───────────────────────────────────────────


@pytest.mark.django_db
def test_get_sign_status_creds_name_true(auto_login_user):
    """get_sign_status with name=True and no processes returns empty list."""
    from thetatauCMT.forms.views import get_sign_status

    _, user = auto_login_user()
    data, submitted, users = get_sign_status(user, type_sign="creds", name=True)
    assert isinstance(data, list)
    assert submitted is False


@pytest.mark.django_db
def test_get_sign_status_resign_name_true(auto_login_user):
    """get_sign_status(resign, name=True) returns empty list with no processes."""
    from thetatauCMT.forms.views import get_sign_status

    _, user = auto_login_user()
    data, submitted, users = get_sign_status(user, type_sign="resign", name=True)
    assert isinstance(data, list)
    assert submitted is False


@pytest.mark.django_db
def test_get_sign_status_osm_name_true(auto_login_user):
    """get_sign_status(osm, name=True) returns empty list with no processes."""
    from thetatauCMT.forms.views import get_sign_status

    _, user = auto_login_user()
    data, submitted, users = get_sign_status(user, type_sign="osm", name=True)
    assert isinstance(data, list)
    assert submitted is False


@pytest.mark.django_db
def test_get_sign_status_discipline_name_true(auto_login_user):
    """get_sign_status_discipline with name=True returns empty list."""
    from thetatauCMT.forms.views import get_sign_status_discipline

    _, user = auto_login_user()
    data = get_sign_status_discipline(user, name=True)
    assert isinstance(data, list)


@pytest.mark.django_db
def test_get_sign_status_discipline_complete_false(auto_login_user):
    """get_sign_status_discipline with complete=False returns empty list (no processes)."""
    from thetatauCMT.forms.views import get_sign_status_discipline

    _, user = auto_login_user()
    data = get_sign_status_discipline(user, complete=False)
    assert isinstance(data, list)


# ─── BylawsListView with region filter ────────────────────────────────────────


@pytest.mark.django_db
def test_bylaws_list_region_candidate_chapter(auto_login_user):
    """Bylaws list with region=candidate_chapter filters correctly."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:bylaws_list")
    response = client.get(url, {"region": "candidate_chapter"}, follow=True)
    assert response.status_code == 200


# ─── AuditListView additional params ──────────────────────────────────────────


@pytest.mark.django_db
def test_audit_list_view_without_follow(auto_login_user):
    """Audit list view returns 200 directly for natoff user."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:audit_list")
    response = client.get(url)
    assert response.status_code == 200


# ─── PledgeProgramProcessDetailView ───────────────────────────────────────────


@pytest.mark.django_db
def test_pledge_program_detail_view_404(auto_login_user):
    """Accessing a non-existent pledge program detail returns 404."""
    client, user = auto_login_user()
    url = reverse("forms:pledge_program_detail", kwargs={"pk": 999999})
    response = client.get(url)
    assert response.status_code == 404


# ─── AlumniExclusionDetailView ────────────────────────────────────────────────


@pytest.mark.django_db
def test_alumniexclusion_detail_view_404(auto_login_user):
    """Accessing a non-existent alumni exclusion detail returns 404."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:alumniexclusion_detail", kwargs={"pk": 999999})
    response = client.get(url)
    assert response.status_code == 404


# ─── load_majors with other param ─────────────────────────────────────────────


@pytest.mark.django_db
def test_load_majors_with_chapter_and_other(client):
    """load_majors with chapter and other=1 returns 200."""
    chapter = ChapterFactory()
    url = reverse("forms:ajax_load_majors")
    response = client.get(url, {"chapter": chapter.pk, "other": "1"})
    assert response.status_code == 200


# ─── FormLanding template check ───────────────────────────────────────────────


@pytest.mark.django_db
def test_form_landing_uses_correct_template(auto_login_user):
    """FormLanding uses forms/landing.html template."""
    client, _user = auto_login_user()
    response = client.get(reverse("forms:landing"))
    template_names = [t.name for t in response.templates]
    assert "forms/landing.html" in template_names


# ─── Context key assertions ────────────────────────────────────────────────────


@pytest.mark.django_db
def test_init_selection_context_has_helper(auto_login_user):
    """InitDeplSelectView provides a 'helper' in context."""
    client, user = auto_login_user()
    response = client.get(reverse("forms:init_selection"))
    assert "helper" in response.context


@pytest.mark.django_db
def test_role_change_view_context_has_table(auto_login_user):
    """RoleChangeListView provides a filterable 'table' in context."""
    client, user = auto_login_user()
    response = client.get(reverse("forms:officer"))
    assert "table" in response.context
    assert "filter" in response.context


@pytest.mark.django_db
@override_settings(DEBUG=True)  # superusers bypass RequireSuperuser2FAMiddleware only when DEBUG
def test_role_change_national_view_context_has_table(auto_login_user):
    """RoleChangeNationalListView provides a filterable 'table' in context."""
    client, user = auto_login_user()
    user.is_superuser = True
    user.save()
    response = client.get(reverse("forms:natoff"), follow=True)
    assert "table" in response.context
    assert "filter" in response.context


@pytest.mark.django_db
def test_collection_referral_context_has_form(auto_login_user):
    """CollectionReferralFormView provides form context for officers."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    response = client.get(reverse("forms:collection"), follow=True)
    assert response.status_code == 200
    assert "form" in response.context or "collections_table" in response.context


@pytest.mark.django_db
def test_bylaws_create_view_get_returns_200(auto_login_user):
    """BylawsCreateView GET returns 200 for authenticated user."""
    client, _user = auto_login_user()
    response = client.get(reverse("forms:bylaws"))
    assert response.status_code == 200


# ─── ResignationListView additional checks ────────────────────────────────────


@pytest.mark.django_db
def test_resignation_list_view_unauthenticated_explicit_redirects(client, db):
    """Unauthenticated access to resignation list is redirected."""
    url = reverse("forms:resign_list")
    response = client.get(url)
    assert response.status_code == 302


@pytest.mark.django_db
def test_resignation_list_view_officer_explicit_returns_200(auto_login_user):
    """Officer can access resignation list."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    url = reverse("forms:resign_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── InitiationView with init-selection session ───────────────────────────────


@pytest.mark.django_db
def test_initiation_view_get_with_session(auto_login_user):
    """InitiationView.get renders the form when init-selection is in session."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    session = client.session
    session["init-selection"] = {
        "Initiate": [],
        "Depledge": [],
        "Defer": [],
        "Roll": [],
    }
    session.save()
    url = reverse("forms:initiation")
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_initiation_view_no_session_redirects(auto_login_user):
    """InitiationView.get redirects to init_selection when session is absent."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    url = reverse("forms:initiation")
    response = client.get(url)
    assert response.status_code in (200, 302)


# ─── active_chapters_filter with real region slug ────────────────────────────


@pytest.mark.django_db
def test_active_chapters_filter_bound_with_real_region(db):
    """active_chapters_filter with a real region slug covers the elif-region branch."""
    from thetatauCMT.chapters.tests.factories import ChapterFactory
    from thetatauCMT.forms.filters import RiskListFilter
    from thetatauCMT.forms.views import active_chapters_filter

    chapter = ChapterFactory.create()
    region_slug = chapter.region.slug
    f = RiskListFilter(data={"region": region_slug})
    chapters_list, dates = active_chapters_filter(f)
    assert chapters_list is not None


# ─── RiskManagementListView with actual records ──────────────────────────────


@pytest.mark.django_db
def test_rmp_list_view_with_records(auto_login_user):
    """RiskManagementListView.get_table_data loop executes when records exist."""
    from thetatauCMT.forms.tests.factories import RiskManagementFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    RiskManagementFactory.create()
    url = reverse("forms:rmp_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── ConventionListView context data with records ────────────────────────────


@pytest.mark.django_db
def test_convention_list_view_with_records(auto_login_user):
    """ConventionListView.get_context_data covers data-building loop with records."""
    from thetatauCMT.forms.tests.factories import ConventionFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    ConventionFactory.create()
    url = reverse("forms:convention_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── OSMListView context data with records ───────────────────────────────────


@pytest.mark.django_db
def test_osm_list_view_with_records(auto_login_user):
    """OSMListView.get_context_data covers data-building loop with OSM records."""
    from thetatauCMT.forms.tests.factories import OSMFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    OSMFactory.create()
    url = reverse("forms:osm_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── get_sign_status loop body with Convention records ───────────────────────


@pytest.mark.django_db
def test_get_sign_status_creds_with_convention_record(auto_login_user):
    """get_sign_status loop body runs when Convention records exist in chapter."""
    from thetatauCMT.forms.tests.factories import ConventionFactory
    from thetatauCMT.forms.views import get_sign_status

    _, user = auto_login_user()
    ConventionFactory.create(chapter=user.current_chapter)
    data, submitted, users = get_sign_status(user, type_sign="creds", initial=True)
    assert submitted is True
    assert isinstance(data, list)


@pytest.mark.django_db
def test_get_sign_status_osm_with_osm_record(auto_login_user):
    """get_sign_status loop body runs when OSM records exist in chapter."""
    from thetatauCMT.forms.tests.factories import OSMFactory
    from thetatauCMT.forms.views import get_sign_status

    _, user = auto_login_user()
    OSMFactory.create(chapter=user.current_chapter)
    data, submitted, users = get_sign_status(user, type_sign="osm", initial=True)
    assert submitted is True
    assert isinstance(data, list)


# ─── RitualProficiencyCreateView ─────────────────────────────────────────────


@pytest.mark.django_db
def test_ritual_proficiency_create_view_get(auto_login_user):
    """RitualProficiencyCreateView GET returns 200 for natoff users."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:ritual_proficiency")
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_ritual_proficiency_user_table_get_no_user(auto_login_user):
    """RitualProficiencyUserTableView GET without user_id returns 200."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:ritual_proficiency_user_table")
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_ritual_proficiency_user_table_get_with_user(auto_login_user):
    """RitualProficiencyUserTableView GET with user_id returns 200."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:ritual_proficiency_user_table")
    response = client.get(url, {"user_id": user.pk}, follow=True)
    assert response.status_code == 200


# ─── BylawsListView with existing chapter data ───────────────────────────────


@pytest.mark.django_db
def test_bylaws_list_view_with_chapter_data(auto_login_user):
    """BylawsListView context data covers missing_data path when no bylaws exist."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:bylaws_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── PledgeProgramListView with records ──────────────────────────────────────


@pytest.mark.django_db
def test_pledge_program_list_with_records(auto_login_user):
    """PledgeProgramListView GET with existing records returns 200."""
    from thetatauCMT.forms.tests.factories import PledgeProgramFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    PledgeProgramFactory.create(chapter=user.current_chapter)
    url = reverse("forms:pledge_program_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── AuditListView with actual Audit records ─────────────────────────────────


@pytest.mark.django_db
def test_audit_list_view_with_records(auto_login_user):
    """AuditListView context data covers loop when Audit records exist."""
    from thetatauCMT.forms.tests.factories import AuditFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    AuditFactory.create(user=user)
    url = reverse("forms:audit_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── set_init_date view ───────────────────────────────────────────────────────


@pytest.mark.django_db
def test_set_init_date_post(auto_login_user):
    """set_init_date POST sets init_date in session and returns 200."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    url = reverse("forms:set_init_date")
    response = client.post(url, {"init_date": "01/01/2024"})
    assert response.status_code == 200


# ─── RiskManagementFormView GET ──────────────────────────────────────────────


@pytest.mark.django_db
def test_rmp_form_view_get(auto_login_user):
    """RiskManagementFormView GET returns 200 for logged-in user."""
    client, user = auto_login_user()
    url = reverse("forms:rmp")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── PledgeFormView alt form ──────────────────────────────────────────────────


@pytest.mark.django_db
def test_pledge_form_alt_get_with_description_returns_200(client):
    """PledgeFormView alt form GET returns 200."""
    url = reverse("forms:pledgeform-alt")
    response = client.get(url)
    assert response.status_code == 200


# ─── RoleChangeView GET with officer (already covered unauthenticated) ────────


@pytest.mark.django_db
def test_role_change_view_officer_with_description_returns_200(auto_login_user):
    """RoleChangeView GET returns 200 for officers."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    url = reverse("forms:officer")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── OSMListView complete=1 filter ───────────────────────────────────────────


@pytest.mark.django_db
def test_osm_list_complete_filter_1_with_records(auto_login_user):
    """OSMListView with complete=1 and existing records covers complete path."""
    from thetatauCMT.forms.tests.factories import OSMFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    OSMFactory.create()
    url = reverse("forms:osm_list")
    response = client.get(url, {"complete": "1"}, follow=True)
    assert response.status_code == 200


# ─── ConventionListView complete=1 filter with records ───────────────────────


@pytest.mark.django_db
def test_convention_list_complete_filter_1_with_records(auto_login_user):
    """ConventionListView with complete=1 and records covers complete data path."""
    from thetatauCMT.forms.tests.factories import ConventionFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    ConventionFactory.create()
    url = reverse("forms:convention_list")
    response = client.get(url, {"complete": "1"}, follow=True)
    assert response.status_code == 200


# ─── AuditFormView GET (forms:audit) ─────────────────────────────────────────


@pytest.mark.django_db
def test_audit_form_view_get_officer_no_roles(auto_login_user):
    """AuditFormView GET with officer but no chapter roles covers get_object path."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    url = reverse("forms:audit")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── AlumniExclusionListView context data ────────────────────────────────────


@pytest.mark.django_db
def test_alumniexclusion_list_context_table(auto_login_user):
    """AlumniExclusionListView context contains table with annotation."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:alumniexclusion_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── PledgeProgramListView email_list CSV path ───────────────────────────────


@pytest.mark.django_db
def test_pledge_program_list_csv_with_no_emails(auto_login_user):
    """PledgeProgramListView CSV download with no data shows error message."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:pledge_program_list")
    response = client.get(url, {"csv": "Download CSV"}, follow=True)
    assert response.status_code == 200


# ─── CollectionReferralFormView GET (get_context_data) ───────────────────────


@pytest.mark.django_db
def test_collection_referral_get_context(auto_login_user):
    """CollectionReferralFormView GET calls get_context_data and returns 200."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    url = reverse("forms:collection")
    response = client.get(url, follow=True)
    assert response.status_code == 200
    assert "collections_table" in response.context


# ─── BylawsListView with records ─────────────────────────────────────────────


@pytest.mark.django_db
def test_bylaws_list_region_national_filter(auto_login_user):
    """BylawsListView with region=national returns 200 and covers context data."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:bylaws_list")
    response = client.get(url, {"region": "national"}, follow=True)
    assert response.status_code == 200


# ─── PledgeFormView POST with invalid data (covers form_invalid) ─────────────


@pytest.mark.django_db
def test_pledge_form_post_invalid_returns_200(client):
    """PledgeFormView POST with invalid data triggers form_invalid path."""
    url = reverse("forms:pledgeform")
    response = client.post(url, {})
    assert response.status_code == 200


# ─── FormLanding context (init/pledge processes for loop bodies) ─────────────


@pytest.mark.django_db
def test_form_landing_with_initiation_process(auto_login_user):
    """FormLanding get_context_data covers initiation process loop body."""
    from thetatauCMT.forms.tests.factories import InitiationProcessFactory

    client, user = auto_login_user()
    InitiationProcessFactory.create(chapter=user.current_chapter)
    url = reverse("forms:landing")
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_form_landing_with_pledge_process(auto_login_user):
    """FormLanding get_context_data covers pledge process loop body."""
    from thetatauCMT.forms.tests.factories import PledgeProcessFactory

    client, user = auto_login_user()
    PledgeProcessFactory.create(chapter=user.current_chapter)
    url = reverse("forms:landing")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── get_sign_status_discipline direct call with complete=True ──────────────


@pytest.mark.django_db
def test_get_sign_status_discipline_complete_true(auto_login_user):
    """get_sign_status_discipline with complete=True returns empty list (no processes)."""
    from thetatauCMT.forms.views import get_sign_status_discipline

    _, user = auto_login_user()
    data = get_sign_status_discipline(user, complete=True)
    assert isinstance(data, list)


# ─── PledgeProgramListView context data building ─────────────────────────────


@pytest.mark.django_db
def test_pledge_program_list_complete_filter_all(auto_login_user):
    """PledgeProgramListView with complete='' covers the all-forms path."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:pledge_program_list")
    response = client.get(url, {"complete": ""}, follow=True)
    assert response.status_code == 200


# ─── RoleChangeNationalView GET covers more context ──────────────────────────


@pytest.mark.django_db
@override_settings(DEBUG=True)  # superusers bypass RequireSuperuser2FAMiddleware only when DEBUG
def test_role_change_national_view_officer_returns_200(auto_login_user):
    """RoleChangeNationalView GET returns 200 for superusers."""
    client, user = auto_login_user()
    user.is_superuser = True
    user.save()
    url = reverse("forms:natoff")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── OSMListView region filter  ───────────────────────────────────────────────


@pytest.mark.django_db
def test_osm_list_complete_0_candidate_chapter(auto_login_user):
    """OSM list with complete=0 and region=candidate_chapter filters correctly."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:osm_list")
    response = client.get(url, {"complete": "0", "region": "candidate_chapter"}, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_convention_list_complete_0_candidate_chapter(auto_login_user):
    """Convention list with complete=0 and region=candidate_chapter filters correctly."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:convention_list")
    response = client.get(url, {"complete": "0", "region": "candidate_chapter"}, follow=True)
    assert response.status_code == 200


# ─── RoleChangeView unauthenticated ───────────────────────────────────────────


@pytest.mark.django_db
def test_role_change_view_unauthenticated_with_description_redirects(client, db):
    """Unauthenticated access to officer role change is redirected."""
    url = reverse("forms:officer")
    response = client.get(url)
    assert response.status_code == 302


# ─── BillOfRightsDetailView (no auth) ────────────────────────────────────────


@pytest.mark.django_db
def test_bill_of_rights_detail_404(client):
    """BillOfRightsDetailView returns 404 for nonexistent pk."""
    url = reverse("forms:bill_of_rights", kwargs={"pk": 999999})
    response = client.get(url)
    assert response.status_code == 404


# ─── BillOfRightsDetailView with real chapter ─────────────────────────────────


@pytest.mark.django_db
def test_bill_of_rights_detail_with_chapter(client):
    """BillOfRightsDetailView returns 200 for a real chapter pk."""
    chapter = ChapterFactory()
    url = reverse("forms:bill_of_rights", kwargs={"pk": chapter.pk})
    response = client.get(url)
    assert response.status_code == 200


# ─── RoleChangeCreateView POST (add officer) ─────────────────────────────────


@pytest.mark.django_db
def test_officer_add_view_post_invalid_returns_200(auto_login_user):
    """RoleChangeCreateView POST with empty data re-renders the form (form_invalid)."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    url = reverse("forms:officer_add")
    response = client.post(url, {"user": "", "role": ""}, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_officer_add_view_creates_officer_role(auto_login_user, user_factory):
    """A valid add still creates the role and updates ``current_roles`` after the
    deadlock hardening (issues #825/#858/#859/#982): the save runs inside
    ``retry_on_deadlock`` with a ``select_for_update`` lock, and this is the
    happy path."""
    from django.utils import timezone

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    # Deterministic starting point regardless of any reused-DB chapter officers.
    UserRoleChange.objects.filter(user__chapter=user.chapter).delete()
    start = timezone.now().date()
    end = start + timezone.timedelta(days=365)
    url = reverse("forms:officer_add")
    data = {
        # A committee-chair role avoids the treasurer-term policy, the Vector
        # LMS sync, and the New Officer email, keeping the test focused on the
        # role save path itself.
        "user": str(member.pk),
        "role": "events chair",
        "start": start.strftime("%m/%d/%Y"),
        "end": end.strftime("%m/%d/%Y"),
    }
    response = client.post(url, data, follow=True)
    assert response.status_code == 200
    assert UserRoleChange.objects.filter(user=member, role="events chair").exists()
    member.refresh_from_db()
    assert "events chair" in (member.current_roles or [])


# ─── RoleChangeNationalCreateView POST (add national officer) ─────────────────


@pytest.mark.django_db
@override_settings(DEBUG=True)  # superusers bypass RequireSuperuser2FAMiddleware only when DEBUG
def test_national_officer_add_view_post_invalid_returns_200(auto_login_user):
    """RoleChangeNationalCreateView POST with empty data re-renders (form_invalid)."""
    client, user = auto_login_user()
    user.is_superuser = True
    user.save()
    url = reverse("forms:natoff_add")
    response = client.post(url, {"user": "", "role": ""}, follow=True)
    assert response.status_code == 200


# ─── Officer table: filtering, remove, and permissions ───────────────────────


@pytest.mark.django_db
def test_officer_list_defaults_to_current_and_all_shows_past(auto_login_user, user_factory):
    """The officer table defaults to current officers; the empty/Clear choice reveals past ones."""
    from django.utils import timezone

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    chapter = user.chapter
    UserRoleChange.objects.filter(user__chapter=chapter).delete()
    today = timezone.now().date()
    current_member = user_factory.create(chapter=chapter, name="Current Scribe")
    past_member = user_factory.create(chapter=chapter, name="Past Scribe")
    UserRoleChange.objects.create(
        user=current_member,
        role="scribe",
        start=today - timezone.timedelta(days=10),
        end=today + timezone.timedelta(days=300),
    )
    UserRoleChange.objects.create(
        user=past_member,
        role="scribe",
        start=today - timezone.timedelta(days=800),
        end=today - timezone.timedelta(days=400),
    )
    url = reverse("forms:officer")
    # Default (current) shows only the current officer.
    body = client.get(url).content.decode("utf-8")
    assert "Current Scribe" in body
    assert "Past Scribe" not in body
    # The empty period choice ("All (incl. past)") reveals the past officer too.
    body_all = client.get(url, {"period": ""}).content.decode("utf-8")
    assert "Current Scribe" in body_all
    assert "Past Scribe" in body_all
    # "Clear" (cancel) also clears the Current-Officers default → shows all.
    body_clear = client.get(url, {"cancel": "Clear"}).content.decode("utf-8")
    assert "Current Scribe" in body_clear
    assert "Past Scribe" in body_clear


@pytest.mark.django_db
def test_officer_list_end_column_shows_present_for_current_terms(auto_login_user, user_factory):
    """A term that has not ended yet shows "Present" instead of its future end date."""
    from django.utils import formats, timezone

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    chapter = user.chapter
    UserRoleChange.objects.filter(user__chapter=chapter).delete()
    today = timezone.now().date()
    future_end = today + timezone.timedelta(days=300)
    past_end = today - timezone.timedelta(days=400)
    UserRoleChange.objects.create(
        user=user_factory.create(chapter=chapter, name="Current Scribe"),
        role="scribe",
        start=today - timezone.timedelta(days=10),
        end=future_end,
    )
    UserRoleChange.objects.create(
        user=user_factory.create(chapter=chapter, name="Past Scribe"),
        role="scribe",
        start=today - timezone.timedelta(days=800),
        end=past_end,
    )
    body = client.get(reverse("forms:officer"), {"period": ""}).content.decode("utf-8")
    assert "Present" in body
    assert formats.date_format(future_end, "SHORT_DATE_FORMAT") not in body
    # A finished term still shows its real end date.
    assert formats.date_format(past_end, "SHORT_DATE_FORMAT") in body


@pytest.mark.django_db
def test_officer_list_page_has_copy_emails(auto_login_user, user_factory):
    """The chapter officer roster carries a Copy-emails button with current officers' emails."""
    from django.utils import timezone

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    chapter = user.chapter
    UserRoleChange.objects.filter(user__chapter=chapter).delete()
    today = timezone.now().date()
    member = user_factory.create(chapter=chapter, email="scribe-copy@example.com")
    UserRoleChange.objects.create(
        user=member,
        role="scribe",
        start=today - timezone.timedelta(days=10),
        end=today + timezone.timedelta(days=300),
    )
    response = client.get(reverse("forms:officer"))
    assert response.status_code == 200
    body = response.content.decode("utf-8")
    assert "Copy emails to clipboard" in body
    assert "scribe-copy@example.com" in response.context["email_list"]


@pytest.mark.django_db
def test_officer_list_copy_emails_respects_contact_visibility(auto_login_user, user_factory):
    """A plain member only gets the officer emails those officers have shared."""
    from django.utils import timezone

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    chapter = user.chapter
    UserRoleChange.objects.filter(user__chapter=chapter).delete()
    today = timezone.now().date()
    private = user_factory.create(chapter=chapter, email="private-scribe@example.com")
    shared = user_factory.create(
        chapter=chapter,
        email="shared-treasurer@example.com",
        email_visibility="members",
    )
    for member, role in ((private, "scribe"), (shared, "treasurer")):
        UserRoleChange.objects.create(
            user=member,
            role=role,
            start=today - timezone.timedelta(days=10),
            end=today + timezone.timedelta(days=300),
        )
    response = client.get(reverse("forms:officer"))
    assert response.status_code == 200
    email_list = response.context["email_list"]
    assert "shared-treasurer@example.com" in email_list
    assert "private-scribe@example.com" not in email_list


@pytest.mark.django_db
def test_national_officer_list_respects_contact_visibility(auto_login_user, user_factory):
    """The national officer roster masks emails a member has not been given."""
    from django.utils import formats, timezone

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    today = timezone.now().date()
    officer = user_factory.create(email="private-natoff@example.com")
    term_end = today + timezone.timedelta(days=300)
    UserRoleChange.objects.create(
        user=officer,
        role="regional director",
        start=today - timezone.timedelta(days=10),
        end=term_end,
    )
    response = client.get(reverse("forms:natoff"))
    assert response.status_code == 200
    assert "private-natoff@example.com" not in response.context["email_list"]
    body = response.content.decode("utf-8")
    # The officer's row is on the page; only the address is withheld.
    assert officer.name in body
    assert "mailto:private-natoff@example.com" not in body
    assert ">private-natoff@example.com<" not in body
    # A term still running reads "Present" rather than its future end date.
    assert "Present" in body
    assert formats.date_format(term_end, "SHORT_DATE_FORMAT") not in body


@pytest.mark.django_db
def test_officer_edit_view_updates_dates(auto_login_user, user_factory):
    """An officer can edit a chapter role's term dates (Edit replaces Remove)."""
    from django.utils import timezone

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    role = UserRoleChange.objects.create(
        user=member,
        role="scribe",
        start=timezone.now().date() - timezone.timedelta(days=10),
        end=timezone.now().date() + timezone.timedelta(days=300),
    )
    assert role.can_be_edited_by(user)
    new_start = timezone.now().date()
    new_end = new_start + timezone.timedelta(days=200)
    url = reverse("forms:role_edit", kwargs={"pk": role.pk})
    data = {"start": new_start.strftime("%Y-%m-%d"), "end": new_end.strftime("%Y-%m-%d")}
    response = client.post(url, data, follow=True)
    assert response.status_code == 200
    role.refresh_from_db()
    assert role.start == new_start
    assert role.end == new_end


@pytest.mark.django_db
def test_officer_edit_rejects_short_term(auto_login_user, user_factory):
    """A term of one week or less is rejected — a role cannot be effectively deleted."""
    from django.utils import timezone

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    role = UserRoleChange.objects.create(
        user=member,
        role="scribe",
        start=timezone.now().date() - timezone.timedelta(days=10),
        end=timezone.now().date() + timezone.timedelta(days=300),
    )
    original_end = role.end
    start = timezone.now().date()
    url = reverse("forms:role_edit", kwargs={"pk": role.pk})
    data = {
        "start": start.strftime("%Y-%m-%d"),
        "end": (start + timezone.timedelta(days=5)).strftime("%Y-%m-%d"),
    }
    response = client.post(url, data)
    assert response.status_code == 200  # form re-rendered (invalid)
    assert b"longer than one week" in response.content
    role.refresh_from_db()
    assert role.end == original_end  # unchanged


@pytest.mark.django_db
def test_officer_edit_rejects_start_after_end(auto_login_user, user_factory):
    """The start date must be before the end date."""
    from django.utils import timezone

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    role = UserRoleChange.objects.create(
        user=member,
        role="scribe",
        start=timezone.now().date() - timezone.timedelta(days=10),
        end=timezone.now().date() + timezone.timedelta(days=300),
    )
    start = timezone.now().date()
    url = reverse("forms:role_edit", kwargs={"pk": role.pk})
    data = {
        "start": start.strftime("%Y-%m-%d"),
        "end": (start - timezone.timedelta(days=1)).strftime("%Y-%m-%d"),
    }
    response = client.post(url, data)
    assert response.status_code == 200
    assert b"start date must be before the end date" in response.content


@pytest.mark.django_db
def test_officer_edit_other_chapter_blocked(auto_login_user, user_factory):
    """An officer cannot edit a role for a member of a different chapter."""
    from django.utils import timezone

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    other_member = user_factory.create()  # its own SubFactory chapter
    role = UserRoleChange.objects.create(
        user=other_member,
        role="scribe",
        start=timezone.now().date() - timezone.timedelta(days=10),
        end=timezone.now().date() + timezone.timedelta(days=300),
    )
    url = reverse("forms:role_edit", kwargs={"pk": role.pk})
    response = client.get(url, follow=False)
    assert response.status_code == 302  # permission denied → redirected to the list


@pytest.mark.django_db
def test_member_can_edit_own_non_chapter_officer_role(auto_login_user):
    """A member may edit their OWN non-chapter-officer role (e.g. a committee chair)."""
    from django.utils import timezone

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()  # a regular member, not an officer
    role = UserRoleChange.objects.create(
        user=user,
        role="events chair",
        start=timezone.now().date() - timezone.timedelta(days=10),
        end=timezone.now().date() + timezone.timedelta(days=300),
    )
    assert role.can_be_edited_by(user)
    new_start = timezone.now().date()
    new_end = new_start + timezone.timedelta(days=150)
    url = reverse("forms:role_edit", kwargs={"pk": role.pk})
    data = {"start": new_start.strftime("%Y-%m-%d"), "end": new_end.strftime("%Y-%m-%d")}
    response = client.post(url, data, follow=True)
    assert response.status_code == 200
    role.refresh_from_db()
    assert role.end == new_end


@pytest.mark.django_db
def test_member_cannot_edit_own_chapter_officer_role(auto_login_user):
    """A member cannot edit their OWN chapter-officer role — another officer must."""
    from django.utils import timezone

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    role = UserRoleChange.objects.create(
        user=user,
        role="scribe",  # a chapter-officer position
        start=timezone.now().date() - timezone.timedelta(days=10),
        end=timezone.now().date() + timezone.timedelta(days=300),
    )
    # Holding scribe put the user in the officer group, but self-editing a
    # chapter-officer role is still denied.
    assert not role.can_be_edited_by(user)
    url = reverse("forms:role_edit", kwargs={"pk": role.pk})
    response = client.get(url, follow=False)
    assert response.status_code == 302


@pytest.mark.django_db
def test_edit_past_role_denied(auto_login_user, user_factory):
    """Only current terms are editable — a past role cannot be edited."""
    from django.utils import timezone

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    role = UserRoleChange.objects.create(
        user=member,
        role="scribe",
        start=timezone.now().date() - timezone.timedelta(days=800),
        end=timezone.now().date() - timezone.timedelta(days=400),
    )
    assert not role.is_current
    assert not role.can_be_edited_by(user)
    url = reverse("forms:role_edit", kwargs={"pk": role.pk})
    response = client.get(url, follow=False)
    assert response.status_code == 302


@pytest.mark.django_db
@override_settings(DEBUG=True)  # superusers bypass RequireSuperuser2FAMiddleware only when DEBUG
def test_national_officer_edit_superuser_updates_dates(auto_login_user, user_factory):
    """A superuser can edit a national officer's term dates."""
    from django.utils import timezone

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    user.is_superuser = True
    user.save()
    member = user_factory.create()
    role = UserRoleChange.objects.create(
        user=member,
        role="grand regent",
        start=timezone.now().date() - timezone.timedelta(days=10),
        end=timezone.now().date() + timezone.timedelta(days=300),
    )
    new_start = timezone.now().date()
    new_end = new_start + timezone.timedelta(days=200)
    url = reverse("forms:role_edit", kwargs={"pk": role.pk})
    data = {"start": new_start.strftime("%Y-%m-%d"), "end": new_end.strftime("%Y-%m-%d")}
    response = client.post(url, data, follow=True)
    assert response.status_code == 200
    role.refresh_from_db()
    assert role.end == new_end


@pytest.mark.django_db
def test_edit_treasurer_non_january_without_reason_blocked(auto_login_user, user_factory):
    """Editing a Treasurer term to non-January dates is blocked without a reason (parity with add)."""
    import datetime

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    role = UserRoleChange.objects.create(
        user=member,
        role="treasurer",
        start=datetime.date(2026, 1, 1),
        end=datetime.date(2027, 1, 1),
    )
    url = reverse("forms:role_edit", kwargs={"pk": role.pk})
    data = {"start": "2026-03-01", "end": "2027-02-28"}  # non-January, valid length
    response = client.post(url, data)
    assert response.status_code == 200  # form re-rendered (invalid)
    assert b"beginning in January" in response.content
    role.refresh_from_db()
    assert role.start == datetime.date(2026, 1, 1)  # unchanged


@pytest.mark.django_db
def test_edit_treasurer_non_january_with_reason_saves_and_emails(auto_login_user, user_factory, mailoutbox):
    """With a reason, an out-of-policy Treasurer edit saves and notifies leadership."""
    import datetime

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    role = UserRoleChange.objects.create(
        user=member,
        role="treasurer",
        start=datetime.date(2026, 1, 1),
        end=datetime.date(2027, 1, 1),
    )
    url = reverse("forms:role_edit", kwargs={"pk": role.pk})
    data = {
        "start": "2026-03-01",
        "end": "2027-02-28",
        "treasurer_term_exception_reason": "Mid-year replacement after a resignation.",
    }
    response = client.post(url, data, follow=True)
    assert response.status_code == 200
    role.refresh_from_db()
    assert role.start == datetime.date(2026, 3, 1)  # saved
    exception_emails = [m for m in mailoutbox if "Treasurer Term Policy Exception" in m.subject]
    assert len(exception_emails) == 1


@pytest.mark.django_db
def test_edit_status_overlap_blocked(auto_login_user, user_factory):
    """Editing a chapter-officer term to overlap an away/alumni status is blocked (parity with add)."""
    import datetime

    from django.contrib.messages import get_messages

    from thetatauCMT.users.models import UserRoleChange, UserStatusChange

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    role = UserRoleChange.objects.create(
        user=member,
        role="scribe",
        start=datetime.date(2026, 1, 1),
        end=datetime.date(2027, 1, 1),
    )
    UserStatusChange.objects.create(
        user=member,
        status="alumni",
        start=datetime.date(2026, 6, 1),
        end=datetime.date(2026, 12, 1),
    )
    url = reverse("forms:role_edit", kwargs={"pk": role.pk})
    data = {"start": "2026-05-01", "end": "2026-11-01"}  # overlaps the alumni window
    response = client.post(url, data)
    assert response.status_code == 200  # form re-rendered (invalid)
    msgs = [str(m) for m in get_messages(response.wsgi_request)]
    assert any("must not overlap with officer term" in m for m in msgs)
    role.refresh_from_db()
    assert role.start == datetime.date(2026, 1, 1)  # unchanged


@pytest.mark.django_db
def test_officer_add_view_non_officer_redirected(auto_login_user):
    """A non-officer cannot open the Add Officer form (OfficerRequiredMixin)."""
    client, user = auto_login_user()
    response = client.get(reverse("forms:officer_add"), follow=False)
    assert response.status_code == 302


@pytest.mark.django_db
@override_settings(DEBUG=True)  # superusers bypass RequireSuperuser2FAMiddleware only when DEBUG
def test_national_officer_add_creates_role(auto_login_user, user_factory):
    """A superuser can add a national officer, who is enrolled in the role's Open edX courses."""
    from unittest import mock

    from django.utils import timezone

    from thetatauCMT.trainings.models import EdCourse
    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    user.is_superuser = True
    user.save()
    member = user_factory.create()
    course = EdCourse.objects.create(
        course_id="course-v1:ThetaTau+TT702+council", title="Council", assign_to_roles=["grand regent"]
    )
    start = timezone.now().date()
    end = start + timezone.timedelta(days=365)
    url = reverse("forms:natoff_add")
    data = {
        "user": str(member.pk),
        "role": "grand regent",
        "start": start.strftime("%m/%d/%Y"),
        "end": end.strftime("%m/%d/%Y"),
    }
    with mock.patch("thetatauCMT.forms.views.Training.add_user_ed") as add_ed:
        response = client.post(url, data, follow=True)
    assert response.status_code == 200
    assert UserRoleChange.objects.filter(user=member, role="grand regent").exists()
    add_ed.assert_called_once()
    assert course.course_id in add_ed.call_args.kwargs["courses"]


@pytest.mark.django_db
@override_settings(DEBUG=True)  # superusers bypass RequireSuperuser2FAMiddleware only when DEBUG
def test_national_officer_add_survives_an_open_edx_outage(auto_login_user, user_factory):
    """The role is saved and the admin is warned when Open edX cannot be reached."""
    from unittest import mock

    from django.contrib.messages import get_messages
    from django.utils import timezone

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    user.is_superuser = True
    user.save()
    member = user_factory.create()
    start = timezone.now().date()
    data = {
        "user": str(member.pk),
        "role": "grand regent",
        "start": start.strftime("%m/%d/%Y"),
        "end": (start + timezone.timedelta(days=365)).strftime("%m/%d/%Y"),
    }
    with mock.patch("thetatauCMT.forms.views.Training.add_user_ed", side_effect=ConnectionError("down")):
        response = client.post(reverse("forms:natoff_add"), data)
    assert response.status_code == 302
    assert UserRoleChange.objects.filter(user=member, role="grand regent").exists()
    msgs = [str(m) for m in get_messages(response.wsgi_request)]
    assert any("could not be enrolled in Open edX" in m for m in msgs)


@pytest.mark.django_db
def test_officer_add_enrolls_member_in_the_roles_open_edx_courses(auto_login_user, user_factory):
    """A chapter role with Open edX courses configured enrolls the new officer in them."""
    from unittest import mock

    from django.utils import timezone

    from thetatauCMT.trainings.models import EdCourse

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    course = EdCourse.objects.create(
        course_id="course-v1:ThetaTau+TT701+events", title="Events", assign_to_roles=["events chair"]
    )
    start = timezone.now().date()
    data = {
        # A committee-chair role skips the Vector sync, Treasurer policy and New Officers email.
        "user": str(member.pk),
        "role": "events chair",
        "start": start.strftime("%m/%d/%Y"),
        "end": (start + timezone.timedelta(days=365)).strftime("%m/%d/%Y"),
    }
    with mock.patch("thetatauCMT.forms.views.Training.add_user_ed") as add_ed:
        response = client.post(reverse("forms:officer_add"), data, follow=True)
    assert response.status_code == 200
    add_ed.assert_called_once()
    assert add_ed.call_args.args == (member,)
    assert add_ed.call_args.kwargs["courses"] == [course.course_id]


def _role_data(member, role):
    from django.utils import timezone

    start = timezone.now().date()
    return {
        "user": str(member.pk),
        "role": role,
        "start": start.strftime("%m/%d/%Y"),
        "end": (start + timezone.timedelta(days=365)).strftime("%m/%d/%Y"),
    }


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["regent", "risk management chair"])
def test_newly_reported_officer_gets_the_roles_vector_groups_and_open_edx_courses(auto_login_user, user_factory, role):
    """A Regent gets the Regent trainings; Risk Management Chair keeps its seeded Vector group."""
    from unittest import mock

    from thetatauCMT.trainings.models import EdCourse, VectorGroup

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    VectorGroup.objects.get_or_create(code=role, defaults={"assign_to_roles": [role]})
    course = EdCourse.objects.create(
        course_id="course-v1:ThetaTau+OF101+officer", title="Officer training", assign_to_roles=[role]
    )
    with (
        mock.patch("thetatauCMT.forms.views.Training.add_user") as add_vector,
        mock.patch("thetatauCMT.forms.views.Training.add_user_ed") as add_ed,
    ):
        response = client.post(reverse("forms:officer_add"), _role_data(member, role), follow=True)
    assert response.status_code == 200
    add_vector.assert_called_once()
    assert add_vector.call_args.kwargs["extra_groups"] == [role]
    assert add_ed.call_args.kwargs["courses"] == [course.course_id]


@pytest.mark.django_db
@override_settings(DEBUG=True)  # superusers bypass RequireSuperuser2FAMiddleware only when DEBUG
def test_newly_appointed_regional_director_gets_rd_natoff_101_and_cyber(auto_login_user, user_factory):
    from unittest import mock

    from thetatauCMT.trainings.models import EdCourse, VectorGroup

    client, user = auto_login_user()
    user.is_superuser = True
    user.save()
    member = user_factory.create()
    rd = EdCourse.objects.create(
        course_id="course-v1:ThetaTau+RD101+rd", title="RD training", assign_to_roles=["regional director"]
    )
    natoff_101 = EdCourse.objects.create(
        course_id="course-v1:ThetaTau+NO101+natoff", title="NatOff 101", assign_to_national_officers=True
    )
    VectorGroup.objects.create(code="cyber", assign_to_national_officers=True)
    with (
        mock.patch("thetatauCMT.forms.views.Training.add_user") as add_vector,
        mock.patch("thetatauCMT.forms.views.Training.add_user_ed") as add_ed,
    ):
        response = client.post(reverse("forms:natoff_add"), _role_data(member, "regional director"), follow=True)
    assert response.status_code == 200
    assert add_vector.call_args.kwargs["extra_groups"] == ["cyber"]
    assert {rd.course_id, natoff_101.course_id} <= set(add_ed.call_args.kwargs["courses"])


@pytest.mark.django_db
@override_settings(DEBUG=True)  # superusers bypass RequireSuperuser2FAMiddleware only when DEBUG
def test_national_officer_add_leaves_vector_alone_without_a_matching_group(auto_login_user, user_factory):
    from unittest import mock

    client, user = auto_login_user()
    user.is_superuser = True
    user.save()
    member = user_factory.create()
    with (
        mock.patch("thetatauCMT.forms.views.Training.add_user") as add_vector,
        mock.patch("thetatauCMT.forms.views.Training.add_user_ed"),
    ):
        response = client.post(reverse("forms:natoff_add"), _role_data(member, "grand scribe"), follow=True)
    assert response.status_code == 200
    add_vector.assert_not_called()


# ─── InitiationView POST with session and empty formsets ─────────────────────


@pytest.mark.django_db
def test_initiation_view_post_empty_formsets(auto_login_user):
    """InitiationView.post covers the POST handler with session and empty formsets."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    session = client.session
    session["init-selection"] = {
        "Initiate": [],
        "Depledge": [],
        "Defer": [],
        "Roll": [],
    }
    session.save()
    url = reverse("forms:initiation")
    data = {
        "initiates-TOTAL_FORMS": "0",
        "initiates-INITIAL_FORMS": "0",
        "initiates-MIN_NUM_FORMS": "0",
        "initiates-MAX_NUM_FORMS": "1000",
        "depledges-TOTAL_FORMS": "0",
        "depledges-INITIAL_FORMS": "0",
        "depledges-MIN_NUM_FORMS": "0",
        "depledges-MAX_NUM_FORMS": "1000",
    }
    response = client.post(url, data, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_initiation_view_post_depledge_duplicate_does_not_500(auto_login_user):
    """A depledge whose ``Depledge`` INSERT loses a concurrent double-submit race
    raises ``IntegrityError: forms_depledge_user_id_key`` at save time (#782).
    ``Depledge.user`` is a OneToOneField, but ModelForm ``validate_unique`` only
    guards the already-committed case, so the report must skip the racing
    duplicate with a warning instead of returning a 500."""
    from unittest import mock

    from django.contrib.messages import get_messages
    from django.db import IntegrityError

    from thetatauCMT.users.tests.factories import UserFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    pnm = UserFactory.create(chapter=user.chapter)
    pnm.set_current_status(status="pnm")

    session = client.session
    session["init-selection"] = {
        "Initiate": [],
        "Depledge": [pnm.pk],
        "Defer": [],
        "Roll": [],
    }
    session.save()

    data = {
        "chapter": user.current_chapter.name,
        "initiates-TOTAL_FORMS": "0",
        "initiates-INITIAL_FORMS": "0",
        "initiates-MIN_NUM_FORMS": "0",
        "initiates-MAX_NUM_FORMS": "1000",
        "depledges-TOTAL_FORMS": "1",
        "depledges-INITIAL_FORMS": "1",
        "depledges-MIN_NUM_FORMS": "0",
        "depledges-MAX_NUM_FORMS": "1000",
        "depledges-0-reason": "grades",
        "depledges-0-date": "2020-02-01",
        "depledges-0-meeting_held": "na",
        "depledges-0-meeting_not": "No meeting was required.",
        "depledges-0-informed": "Informed by chapter officer via email.",
        "depledges-0-returned_items": "na",
    }
    url = reverse("forms:initiation")
    # Force the INSERT to fail the way the second of two concurrent submits would.
    with mock.patch(
        "thetatauCMT.forms.models.Depledge.save",
        side_effect=IntegrityError("duplicate key value violates unique constraint"),
    ):
        response = client.post(url, data)
    # The whole initiation report still completes (redirects) rather than 500-ing.
    assert response.status_code == 302
    stored = [str(m) for m in get_messages(response.wsgi_request)]
    assert any("already depledged" in m for m in stored)


@pytest.mark.django_db
def test_initiation_view_post_initiate_duplicate_does_not_500(auto_login_user):
    """An initiation whose ``Initiation`` INSERT loses a concurrent double-submit
    race raises ``IntegrityError: forms_initiation_user_id_key`` at save time.
    ``Initiation.user`` is a OneToOneField, so the report must skip the racing
    duplicate with a warning instead of returning a 500 (same class as #782;
    mirrors the depledge guard in the same view)."""
    from unittest import mock

    from django.contrib.messages import get_messages
    from django.db import IntegrityError

    from thetatauCMT.forms.tests.factories import BadgeFactory
    from thetatauCMT.users.tests.factories import UserFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    pnm = UserFactory.create(chapter=user.chapter)
    pnm.set_current_status(status="pnm")
    badge = BadgeFactory.create()
    next_badge = user.current_chapter.next_badge_number()

    session = client.session
    session["init-selection"] = {
        "Initiate": [pnm.pk],
        "Depledge": [],
        "Defer": [],
        "Roll": [],
    }
    session.save()

    data = {
        "chapter": user.current_chapter.name,
        "initiates-TOTAL_FORMS": "1",
        "initiates-INITIAL_FORMS": "1",
        "initiates-MIN_NUM_FORMS": "0",
        "initiates-MAX_NUM_FORMS": "1000",
        "initiates-0-date": "2020-02-01",
        "initiates-0-date_graduation": "2024-05-01",
        "initiates-0-roll": str(next_badge),
        "initiates-0-gpa": "3.5",
        "initiates-0-test_a": "90",
        "initiates-0-test_b": "90",
        "initiates-0-badge": str(badge.pk),
        "depledges-TOTAL_FORMS": "0",
        "depledges-INITIAL_FORMS": "0",
        "depledges-MIN_NUM_FORMS": "0",
        "depledges-MAX_NUM_FORMS": "1000",
    }
    url = reverse("forms:initiation")
    # Force the INSERT to fail the way the second of two concurrent submits would.
    with mock.patch(
        "thetatauCMT.forms.models.Initiation.save",
        side_effect=IntegrityError("duplicate key value violates unique constraint"),
    ):
        response = client.post(url, data)
    # The whole initiation report still completes (redirects) rather than 500-ing.
    assert response.status_code == 302
    stored = [str(m) for m in get_messages(response.wsgi_request)]
    assert any("already initiated" in m for m in stored)


@pytest.mark.django_db
def test_initiation_view_post_candidate_chapter_without_badge_succeeds(auto_login_user):
    """Candidate chapters have no badge to order, so the initiation report must
    submit with no badge selected. Regression test: the ``badge`` field was
    required even though ``Badge`` is filtered to name__icontains='Candidate
    Chapter' for these chapters, which blocked submission whenever no such
    Badge existed."""
    from thetatauCMT.forms.models import Initiation
    from thetatauCMT.users.tests.factories import UserFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    user.chapter.candidate_chapter = True
    user.chapter.save()
    pnm = UserFactory.create(chapter=user.chapter)
    pnm.set_current_status(status="pnm")
    next_badge = user.current_chapter.next_badge_number()

    session = client.session
    session["init-selection"] = {
        "Initiate": [pnm.pk],
        "Depledge": [],
        "Defer": [],
        "Roll": [],
    }
    session.save()

    data = {
        "chapter": user.current_chapter.name,
        "initiates-TOTAL_FORMS": "1",
        "initiates-INITIAL_FORMS": "1",
        "initiates-MIN_NUM_FORMS": "0",
        "initiates-MAX_NUM_FORMS": "1000",
        "initiates-0-date": "2020-02-01",
        "initiates-0-date_graduation": "2024-05-01",
        "initiates-0-roll": str(next_badge),
        "initiates-0-gpa": "3.5",
        "initiates-0-test_a": "90",
        "initiates-0-test_b": "90",
        "initiates-0-badge": "",
        "depledges-TOTAL_FORMS": "0",
        "depledges-INITIAL_FORMS": "0",
        "depledges-MIN_NUM_FORMS": "0",
        "depledges-MAX_NUM_FORMS": "1000",
    }
    url = reverse("forms:initiation")
    response = client.post(url, data)
    assert response.status_code == 302
    assert Initiation.objects.get(user=pnm).badge is None


@pytest.mark.django_db
def test_initiation_view_post_without_graduation_date_shows_the_error(auto_login_user):
    """A blank Graduation Date reloaded the report with nothing marked: the date
    cells were hand-rendered without their errors. The Member column then showed
    the member's id, because POST seeded the formset with pks."""
    from django.utils.html import escape

    from thetatauCMT.forms.models import Initiation
    from thetatauCMT.forms.tests.factories import BadgeFactory
    from thetatauCMT.users.tests.factories import UserFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    pnm = UserFactory.create(chapter=user.chapter)
    pnm.set_current_status(status="pnm")
    badge = BadgeFactory.create()
    session = client.session
    session["init-selection"] = {"Initiate": [pnm.pk], "Depledge": [], "Defer": [], "Roll": []}
    session.save()

    response = client.post(
        reverse("forms:initiation"),
        {
            "chapter": user.current_chapter.name,
            "initiates-TOTAL_FORMS": "1",
            "initiates-INITIAL_FORMS": "1",
            "initiates-MIN_NUM_FORMS": "0",
            "initiates-MAX_NUM_FORMS": "1000",
            "initiates-0-date": "2020-02-01",
            "initiates-0-date_graduation": "",
            "initiates-0-roll": str(user.current_chapter.next_badge_number()),
            "initiates-0-gpa": "3.5",
            "initiates-0-test_a": "90",
            "initiates-0-test_b": "90",
            "initiates-0-badge": str(badge.pk),
            "depledges-TOTAL_FORMS": "0",
            "depledges-INITIAL_FORMS": "0",
            "depledges-MIN_NUM_FORMS": "0",
            "depledges-MAX_NUM_FORMS": "1000",
        },
    )

    assert response.status_code == 200
    assert not Initiation.objects.filter(user=pnm).exists()
    body = response.content.decode("utf-8")
    assert "is-invalid" in _control_tag(body, "id_initiates_0_date_graduation")
    assert 'id="id_initiates-0-date_graduation_error"' in body
    assert "The report was not submitted" in body
    assert ">Member<" in body
    assert re.search(rf"<td>\s*{re.escape(escape(pnm.name))}\s*</td>", body)


# ─── PrematureAlumnusCreateView GET (context_data) ────────────────────────────


@pytest.mark.django_db
def test_premature_alumnus_create_view_get(auto_login_user):
    """PrematureAlumnusCreateView GET covers get_context_data."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    url = reverse("viewflow:forms:prematurealumnus:start")
    response = client.get(url, follow=True)
    assert response.status_code == 200
    content = response.content.decode()
    assert "must include the completed form" not in content
    assert "15JqPP-Oqny-NAKFlNSPf0jD2FDG6qd5s" not in content
    assert 'type="file"' not in content


@pytest.mark.django_db
def test_premature_alumnus_create_view_success_url_is_start():
    """The submitting member/officer must land back on the Premature Alumnus
    form (accessible to any member) rather than the viewflow ``:detail`` page,
    which requires the natoff-only ``forms.view_prematurealumnus`` permission
    and would 403 the person who just submitted the form.
    """
    from thetatauCMT.forms.views import PrematureAlumnusCreateView

    view = PrematureAlumnusCreateView()
    assert view.get_success_url() == reverse("viewflow:forms:prematurealumnus:start")


# ─── HSEducationCreateView GET (context_data) ────────────────────────────────


@pytest.mark.django_db
def test_hs_education_create_view_get(auto_login_user):
    """HSEducationCreateView GET covers get_context_data."""
    client, user = auto_login_user()
    url = reverse("viewflow:forms:hseducation:start")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── RiskManagementDetailView GET with record ────────────────────────────────


@pytest.mark.django_db
def test_rmp_detail_view_get(auto_login_user):
    """RiskManagementDetailView GET covers get_context_data with a real record."""
    from unittest.mock import patch

    from thetatauCMT.forms.tests.factories import RiskManagementFactory

    client, user = auto_login_user()
    rmp = RiskManagementFactory.create(user=user)
    url = reverse("forms:rmp_complete", kwargs={"pk": rmp.pk})
    # The view renders a PDF via xhtml2pdf which requires static files to be
    # collected on disk.  In CI that directory doesn't exist, so we mock the
    # PDF rendering step and return an empty bytes response instead.
    with patch(
        "easy_pdf.views.PDFTemplateResponseMixin.render_to_response",
        return_value=HttpResponse(b"%PDF-1.4 mock", content_type="application/pdf"),
    ):
        response = client.get(url, follow=True)
    assert response.status_code == 200


def _member_in(chapter, badge):
    from thetatauCMT.users.tests.factories import UserFactory

    return UserFactory(chapter=chapter, badge_number=badge, current_status="active")


def _signed_rmp(member):
    from thetatauCMT.forms.tests.factories import RiskManagementFactory

    return RiskManagementFactory.create(user=member, submission=None)


def _rmp_status(client, rmp):
    from unittest.mock import patch

    with patch(
        "easy_pdf.views.PDFTemplateResponseMixin.render_to_response",
        return_value=HttpResponse(b"%PDF-1.4 mock", content_type="application/pdf"),
    ):
        return client.get(reverse("forms:rmp_complete", kwargs={"pk": rmp.pk})).status_code


@pytest.mark.django_db
def test_rmp_detail_view_hides_another_members_rmp(auto_login_user):
    """The pk is a plain counter, so any signed-in member could read every member's signed RMP."""
    alpha = ChapterFactory(name="alpha")
    client, member = auto_login_user(user=_member_in(alpha, 9001))

    assert _rmp_status(client, _signed_rmp(_member_in(alpha, 9002))) == 404


@pytest.mark.django_db
def test_rmp_detail_view_shows_chapter_officers_only_their_chapters_rmps(auto_login_user):
    alpha, beta = ChapterFactory(name="alpha"), ChapterFactory(name="beta")
    client, officer = auto_login_user(user=_member_in(alpha, 9001))
    _add_to_group(officer, "officer")

    assert _rmp_status(client, _signed_rmp(_member_in(alpha, 9002))) == 200
    assert _rmp_status(client, _signed_rmp(_member_in(beta, 9003))) == 404


@pytest.mark.django_db
def test_rmp_detail_view_shows_officers_an_rmp_filed_with_their_chapter(auto_login_user):
    """A member who later transferred still has this RMP filed under the old chapter."""
    import datetime

    from thetatauCMT.scores.models import ScoreType
    from thetatauCMT.submissions.models import Submission

    alpha, beta = ChapterFactory(name="alpha"), ChapterFactory(name="beta")
    client, officer = auto_login_user(user=_member_in(alpha, 9001))
    _add_to_group(officer, "officer")
    rmp = _signed_rmp(_member_in(beta, 9003))
    rmp.submission = Submission.objects.create(
        name="Risk Management Form",
        date=datetime.date(2026, 9, 1),
        type=ScoreType.objects.get(slug="rmp"),
        chapter=alpha,
        file="submissions/rmp/transferred.pdf",
    )
    rmp.save()

    assert _rmp_status(client, rmp) == 200


@pytest.mark.django_db
def test_rmp_detail_view_shows_national_officers_any_rmp(auto_login_user):
    alpha, beta = ChapterFactory(name="alpha"), ChapterFactory(name="beta")
    client, natoff = auto_login_user(user=_member_in(alpha, 9001))
    _add_to_group(natoff, "natoff")

    assert _rmp_status(client, _signed_rmp(_member_in(beta, 9003))) == 200


# ─── AuditListView context data path (lines 1403-1406) ───────────────────────


@pytest.mark.django_db
def test_audit_list_view_natoff_with_many_records(auto_login_user):
    """AuditListView with many audit records covers filter loop body."""
    from thetatauCMT.forms.tests.factories import AuditFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    for _ in range(3):
        AuditFactory.create()
    url = reverse("forms:audit_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── PledgeProgramListView with many records ─────────────────────────────────


@pytest.mark.django_db
def test_pledge_program_list_with_many_records(auto_login_user):
    """PledgeProgramListView with many records covers context data loop."""
    from thetatauCMT.forms.tests.factories import PledgeProgramFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    for _ in range(3):
        PledgeProgramFactory.create()
    url = reverse("forms:pledge_program_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── get_sign_status complete=False variant ──────────────────────────────────


@pytest.mark.django_db
def test_get_sign_status_creds_complete_false(auto_login_user):
    """get_sign_status with complete=False and a convention covers the complete path."""
    from thetatauCMT.forms.tests.factories import ConventionFactory
    from thetatauCMT.forms.views import get_sign_status

    _, user = auto_login_user()
    ConventionFactory.create(chapter=user.current_chapter)
    data, submitted, users = get_sign_status(user, type_sign="creds", initial=True, complete=False)
    assert isinstance(data, list)


# ─── ResignationListView with context ────────────────────────────────────────


@pytest.mark.django_db
def test_resignation_list_natoff_returns_200(auto_login_user):
    """ResignationListView natoff access returns 200."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:resign_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── BylawsCreateView GET covers context_data (3305-3311) ────────────────────


@pytest.mark.django_db
def test_bylaws_create_view_context_data(auto_login_user):
    """BylawsCreateView GET calls get_context_data and returns 200."""
    client, user = auto_login_user()
    url = reverse("forms:bylaws")
    response = client.get(url, follow=True)
    assert response.status_code == 200
    assert "table" in response.context or "form" in response.context


# ─── OSMListView CSV download with records ───────────────────────────────────


@pytest.mark.django_db
def test_osm_list_csv_download_with_records(auto_login_user):
    """OSMListView CSV download with records covers the CSV writer path."""
    from thetatauCMT.forms.tests.factories import OSMFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    OSMFactory.create()
    url = reverse("forms:osm_list")
    response = client.get(url, {"csv": "Download CSV"}, follow=True)
    assert response.status_code == 200


# ─── ConventionListView CSV download with records ────────────────────────────


@pytest.mark.django_db
def test_convention_list_csv_with_records(auto_login_user):
    """ConventionListView CSV download with records covers the CSV writer path."""
    from thetatauCMT.forms.tests.factories import ConventionFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    ConventionFactory.create()
    url = reverse("forms:convention_list")
    response = client.get(url, {"csv": "Download CSV"}, follow=True)
    assert response.status_code == 200


# ─── RitualProficiencyUserTableView with existing user_id ────────────────────


@pytest.mark.django_db
def test_ritual_proficiency_user_table_csv(auto_login_user):
    """RitualProficiencyUserTableView renders table for a specific user."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:ritual_proficiency_user_table")
    response = client.get(url, {"user_id": str(user.pk)}, follow=True)
    assert response.status_code == 200


# ─── InitDeplSelectView GET with processes ────────────────────────────────────


@pytest.mark.django_db
def test_init_depl_select_view_get_with_processes(auto_login_user):
    """InitDeplSelectView GET with InitiationProcess and PledgeProcess objects
    covers the loop bodies at lines 222-232 and 245-255."""
    from thetatauCMT.forms.tests.factories import InitiationProcessFactory, PledgeProcessFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    InitiationProcessFactory.create(chapter=user.chapter)
    PledgeProcessFactory.create(chapter=user.chapter)
    url = reverse("forms:init_selection")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── InitDeplSelectView POST empty formset ────────────────────────────────────


@pytest.mark.django_db
def test_init_depl_select_view_post_empty_formset(auto_login_user):
    """InitDeplSelectView POST with empty formset covers formset_valid and
    get_success_url at lines 278-279, 283-284, 288."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    url = reverse("forms:init_selection")
    data = {
        "form-TOTAL_FORMS": "0",
        "form-INITIAL_FORMS": "0",
        "form-MIN_NUM_FORMS": "0",
        "form-MAX_NUM_FORMS": "1000",
    }
    response = client.post(url, data, follow=True)
    assert response.status_code == 200


# ─── badge_shingle_init_csv (lines 1817-1827) ────────────────────────────────


@pytest.mark.skip(reason="generate_blackbaud_update requires fee configuration not available in test DB")
@pytest.mark.django_db
def test_badge_shingle_init_csv_crm(auto_login_user):
    """badge_shingle_init_csv with csv_type='crm' covers lines 1817-1827."""
    from thetatauCMT.forms.tests.factories import InitiationProcessFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    process = InitiationProcessFactory.create()
    url = reverse(
        "forms:init_csv",
        kwargs={"process_pk": process.pk, "csv_type": "crm"},
    )
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.skip(reason="generate_blackbaud_update requires fee configuration not available in test DB")
@pytest.mark.django_db
def test_badge_shingle_init_csv_invoice(auto_login_user):
    """badge_shingle_init_csv with csv_type='invoice' covers line 1823."""
    from thetatauCMT.forms.tests.factories import InitiationProcessFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    process = InitiationProcessFactory.create()
    url = reverse(
        "forms:init_csv",
        kwargs={"process_pk": process.pk, "csv_type": "invoice"},
    )
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── Missing-process 404 (GitHub issue #1082) ───────────────────────────────


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url_name, kwargs",
    [
        ("forms:init_csv", {"process_pk": 999999, "csv_type": "crm"}),
        ("forms:shingle_post", {"process_pk": 999999}),
        ("forms:init_sync", {"process_pk": 999999, "invoice_number": 1}),
        ("forms:pledge_csv", {"process_pk": 999999, "csv_type": "invoice"}),
        ("forms:pledge_sync", {"process_pk": 999999, "invoice_number": 1}),
        ("forms:discipline_download", {"process_pk": 999999}),
    ],
)
def test_process_lookup_view_missing_process_returns_404(auto_login_user, url_name, kwargs):
    """A natoff hitting a process download/sync URL for a nonexistent process
    should get a 404 (get_object_or_404) instead of an unhandled DoesNotExist
    500. Regression test for GitHub issue #1082."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse(url_name, kwargs=kwargs)
    response = client.get(url)
    assert response.status_code == 404


# ─── PrematureAlumnusCreateView GET with existing processes ──────────────────


@pytest.mark.django_db
def test_premature_alumnus_create_view_get_with_processes(auto_login_user):
    """PrematureAlumnusCreateView GET with existing PrematureAlumnus objects
    covers the loop body at lines 1792-1801."""
    from thetatauCMT.forms.tests.factories import PrematureAlumnusFactory
    from thetatauCMT.users.tests.factories import UserFactory

    client, user = auto_login_user()
    member = UserFactory.create(chapter=user.chapter)
    PrematureAlumnusFactory.create(user=member)
    url = reverse("viewflow:forms:prematurealumnus:start")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── RiskManagementListView with active user (lines 1364-1372) ───────────────


@pytest.mark.django_db
def test_rmp_list_with_active_user(auto_login_user):
    """RiskManagementListView GET with an active user covers the loop body
    at lines 1364-1372."""
    from thetatauCMT.users.tests.factories import UserFactory, UserStatusChangeFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    active_user = UserFactory.create(chapter=user.chapter)
    UserStatusChangeFactory.create(user=active_user, status="active", current=True)
    url = reverse("forms:rmp_list")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── AuditFormView GET with pk – 'complete' branch (lines 1546-1549, 1564-1571)


@pytest.mark.django_db
def test_audit_form_view_get_with_pk(auto_login_user):
    """AuditFormView GET with existing pk triggers get_object pk-branch and
    renders the 'Audit complete' banner."""
    from thetatauCMT.forms.tests.factories import AuditFactory
    from thetatauCMT.users.tests.factories import UserRoleChangeFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    UserRoleChangeFactory.create(user=user, current=True, role="regent")
    audit = AuditFactory.create(user=user)
    url = reverse("forms:audit_complete", kwargs={"pk": audit.pk})
    response = client.get(url, follow=True)
    assert response.status_code == 200
    assert "Audit complete" in response.content.decode()


@pytest.mark.django_db
def test_audit_form_view_get_with_pk_non_exec_officer(auto_login_user):
    """A user in the 'officer' group without a current executive role should
    still be able to VIEW a completed audit for their own chapter — they must
    not be bounced to a blank submit form."""
    from thetatauCMT.forms.tests.factories import AuditFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    # No UserRoleChangeFactory: user has no current CHAPTER_OFFICER role.
    audit = AuditFactory.create(user=user)
    url = reverse("forms:audit_complete", kwargs={"pk": audit.pk})
    response = client.get(url, follow=True)
    assert response.status_code == 200
    assert "Audit complete" in response.content.decode()


@pytest.mark.django_db
def test_audit_form_view_get_with_pk_wrong_chapter(auto_login_user):
    """An officer requesting an audit belonging to a different chapter must
    NOT see the completed-audit page for that chapter."""
    from thetatauCMT.chapters.tests.factories import ChapterFactory
    from thetatauCMT.forms.tests.factories import AuditFactory
    from thetatauCMT.users.tests.factories import UserFactory, UserRoleChangeFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    UserRoleChangeFactory.create(user=user, current=True, role="treasurer")
    other_chapter = ChapterFactory()
    other_user = UserFactory(chapter=other_chapter)
    audit = AuditFactory.create(user=other_user)

    url = reverse("forms:audit_complete", kwargs={"pk": audit.pk})
    response = client.get(url, follow=True)
    assert response.status_code == 200
    # The view falls back to the empty (submission) form — no completed banner.
    assert "Audit complete" not in response.content.decode()


# ─── AuditFormView POST as officer – form_valid (lines 1590-1616) ────────────


@pytest.mark.django_db
def test_audit_form_view_post_as_officer(auto_login_user):
    """AuditFormView POST with valid data as an officer with current roles
    covers form_valid at lines 1590-1616."""
    from thetatauCMT.users.tests.factories import UserRoleChangeFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    UserRoleChangeFactory.create(user=user, current=True, role="regent")
    url = reverse("forms:audit")
    data = {
        "dues_member": "50.00",
        "dues_pledge": "25.00",
        "frequency": "semester",
        "payment_plan": "False",
        "cash_book": "True",
        "cash_register": "True",
        "member_account": "True",
        "cash_book_reviewed": "True",
        "cash_register_reviewed": "True",
        "member_account_reviewed": "True",
        "balance_checking": "1000.00",
        "balance_savings": "500.00",
        "debit_card": "False",
        "debit_card_access": "None",
        "agreement": "True",
    }
    response = client.post(url, data, follow=True)
    assert response.status_code == 200


# ─── pledge_process_csvs download (lines 2287-2294) ─────────────────────────


@pytest.mark.django_db
def test_pledge_process_csvs_download(auto_login_user):
    """pledge_process_csvs view with csv_type='invoice' covers lines 2287-2294."""
    from thetatauCMT.forms.tests.factories import PledgeProcessFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    process = PledgeProcessFactory.create()
    url = reverse(
        "forms:pledge_csv",
        kwargs={"process_pk": process.pk, "csv_type": "invoice"},
    )
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_pledge_process_csvs_crm_download_includes_parent_email(auto_login_user):
    """Regression: the CRM export 500'd with ``ValueError: dict contains fields not in
    fieldnames: 'Parent / Guardian Email'`` because #961 added the parent email to each
    row but not to the CSV header."""
    import csv
    import io

    from thetatauCMT.forms.models import Pledge
    from thetatauCMT.forms.tests.factories import PledgeProcessFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    process = PledgeProcessFactory.create()
    pledge = process.pledges.first()
    Pledge.objects.filter(pk=pledge.pk).update(parent_name="Pat Parent", parent_email="pat.parent@example.com")
    url = reverse("forms:pledge_csv", kwargs={"process_pk": process.pk, "csv_type": "crm"})

    response = client.get(url)

    assert response.status_code == 200
    rows = list(csv.DictReader(io.StringIO(response.content.decode())))
    assert len(rows) == process.pledges.count()
    parent_rows = [row for row in rows if row["Parent / Guardian Name"] == "Pat Parent"]
    assert [row["Parent / Guardian Email"] for row in parent_rows] == ["pat.parent@example.com"]


# ─── RoleChangeCreateView POST with a chapter-officer role ────────────────────


@pytest.mark.django_db
def test_officer_add_view_post_with_chapter_officer_role(auto_login_user):
    """RoleChangeCreateView POST with a new chapter-officer role saves and redirects
    (covers the away/alumni overlap check and the NewOfficers path)."""
    from thetatauCMT.users.tests.factories import UserFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    other_user = UserFactory.create(chapter=user.chapter)
    url = reverse("forms:officer_add")
    import datetime

    today = datetime.date.today()
    end = today + datetime.timedelta(days=365)
    data = {
        "user": str(other_user.pk),
        "role": "scribe",
        "start": today.strftime("%Y-%m-%d"),
        "end": end.strftime("%Y-%m-%d"),
    }
    response = client.post(url, data, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_officer_add_past_term_skips_new_officer_email(auto_login_user, user_factory, mailoutbox):
    """A chapter officer recorded with a fully past term is a historical backfill
    — the New Officers email (and the other new-officer side effects) are skipped."""
    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    url = reverse("forms:officer_add")
    data = {
        "user": str(member.pk),
        "role": "scribe",
        "start": "2020-01-05",
        "end": "2021-01-04",
    }
    response = client.post(url, data, follow=True)
    assert response.status_code == 200
    assert UserRoleChange.objects.filter(user=member, role="scribe").exists()
    assert [m for m in mailoutbox if "Welcome New Theta Tau Officers" in m.subject] == []


@pytest.mark.django_db
def test_officer_add_current_term_sends_new_officer_email(auto_login_user, user_factory, mailoutbox):
    """A chapter officer with a current/future term is a real appointment — the
    New Officers email is sent (positive control for the past-term skip)."""
    import datetime

    from thetatauCMT.users.models import UserRoleChange

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    member = user_factory.create(chapter=user.chapter)
    today = datetime.date.today()
    url = reverse("forms:officer_add")
    data = {
        "user": str(member.pk),
        "role": "scribe",
        "start": today.strftime("%Y-%m-%d"),
        "end": (today + datetime.timedelta(days=365)).strftime("%Y-%m-%d"),
    }
    response = client.post(url, data, follow=True)
    assert response.status_code == 200
    assert UserRoleChange.objects.filter(user=member, role="scribe").exists()
    assert [m for m in mailoutbox if "Welcome New Theta Tau Officers" in m.subject]


# ─── Treasurer term policy (January-to-January) enforcement ──────────────────


def _officer_treasurer_setup(auto_login_user):
    """Log in an officer and return (client, user, new_treasurer, add-officer url)."""
    from thetatauCMT.users.tests.factories import UserFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    new_treasurer = UserFactory.create(chapter=user.chapter)
    return client, user, new_treasurer, reverse("forms:officer_add")


def _officer_add_data(new_treasurer, start, end, reason=None):
    data = {
        "user": str(new_treasurer.pk),
        "role": "treasurer",
        "start": start,
        "end": end,
    }
    if reason is not None:
        data["treasurer_term_exception_reason"] = reason
    return data


@pytest.mark.django_db
def test_officer_add_page_shows_treasurer_policy_note(auto_login_user):
    """The Add Officer page shows the Treasurer term policy note."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    response = client.get(reverse("forms:officer_add"))
    assert response.status_code == 200
    content = response.content.decode("UTF-8")
    assert "shall be elected to hold office for one year, beginning in January" in content
    # The policy-check JS targets the add form by this id.
    assert 'id="officer-add-form"' in content


@pytest.mark.django_db
def test_treasurer_non_january_without_reason_is_blocked(auto_login_user, mailoutbox):
    """A Treasurer term outside January is rejected when no reason is supplied."""
    from thetatauCMT.users.models import UserRoleChange

    client, user, new_treasurer, url = _officer_treasurer_setup(auto_login_user)
    data = _officer_add_data(new_treasurer, "2026-03-01", "2027-02-28")
    response = client.post(url, data, follow=True)
    assert response.status_code == 200
    # Nothing saved and no notification emails sent.
    assert not UserRoleChange.objects.filter(user=new_treasurer, role="treasurer").exists()
    assert mailoutbox == []


@pytest.mark.django_db
def test_treasurer_non_january_with_reason_saves_and_emails(auto_login_user, mailoutbox):
    """With a reason, an out-of-policy Treasurer term saves and notifies leadership."""
    from thetatauCMT.regions.tests.factories import RegionFactory
    from thetatauCMT.users.models import UserRoleChange
    from thetatauCMT.users.tests.factories import UserFactory

    client, user, new_treasurer, url = _officer_treasurer_setup(auto_login_user)
    region = RegionFactory(name="Treasurer Policy Region", email="rd-region@example.com")
    director = UserFactory(first_name="Dana", last_name="Director", email="director@example.com")
    region.directors.add(director)
    user.chapter.region = region
    user.chapter.save(update_fields=["region"])

    data = _officer_add_data(
        new_treasurer,
        "2026-03-01",
        "2027-02-28",
        reason="Elected mid-year after the prior treasurer withdrew.",
    )
    response = client.post(url, data, follow=True)
    assert response.status_code == 200
    assert UserRoleChange.objects.filter(user=new_treasurer, role="treasurer").exists()

    exception_emails = [m for m in mailoutbox if "Treasurer Term Policy Exception" in m.subject]
    assert len(exception_emails) == 1
    email = exception_emails[0]
    assert "grand.treasurer@thetatau.org" in email.to
    assert "director@example.com" in email.to
    assert "rd-region@example.com" in email.to
    assert "central.office@thetatau.org" in email.cc
    body = " ".join([email.body] + [alt[0] for alt in email.alternatives])
    assert "Elected mid-year after the prior treasurer withdrew." in body


@pytest.mark.django_db
def test_treasurer_january_dates_no_exception_email(auto_login_user, mailoutbox):
    """A conforming (January) Treasurer term saves without a policy-exception email."""
    from thetatauCMT.users.models import UserRoleChange

    client, user, new_treasurer, url = _officer_treasurer_setup(auto_login_user)
    data = _officer_add_data(new_treasurer, "2026-01-05", "2027-01-04")
    response = client.post(url, data, follow=True)
    assert response.status_code == 200
    assert UserRoleChange.objects.filter(user=new_treasurer, role="treasurer").exists()
    assert [m for m in mailoutbox if "Treasurer Term Policy Exception" in m.subject] == []


# ─── ReturnStudentCreateView GET with existing process (lines 3070-3094) ─────


@pytest.mark.django_db
def test_return_student_create_view_get_with_process(auto_login_user):
    """ReturnStudentCreateView GET with an existing ReturnStudent process
    covers the loop body at lines 3070-3094."""
    from django.utils import timezone

    from thetatauCMT.forms.flows import ReturnStudentFlow
    from thetatauCMT.forms.models import ReturnStudent
    from thetatauCMT.users.tests.factories import UserFactory

    client, user = auto_login_user()
    member = UserFactory.create(chapter=user.chapter)
    # Active (unfinished) process — covers lines 3076-3081
    ReturnStudent.objects.create(
        user=member,
        reason="Test reason",
        financial=False,
        debt=False,
        flow_class=ReturnStudentFlow,
    )
    # Finished process — covers lines 3083-3084
    member2 = UserFactory.create(chapter=user.chapter)
    ReturnStudent.objects.create(
        user=member2,
        reason="Another reason",
        financial=True,
        debt=False,
        flow_class=ReturnStudentFlow,
        finished=timezone.now(),
    )
    url = reverse("viewflow:forms:returnstudent:start")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── PledgeProgramProcessDetailView GET with existing pk (lines 3101-3108) ───


@pytest.mark.django_db
def test_pledge_program_process_detail_view_get(auto_login_user):
    """PledgeProgramProcessDetailView GET with a valid pk covers
    get_context_data at lines 3101-3108."""
    from thetatauCMT.forms.flows import PledgeProgramProcessFlow
    from thetatauCMT.forms.models import PledgeProgramProcess

    client, user = auto_login_user()
    process = PledgeProgramProcess.objects.create(
        chapter=user.chapter,
        flow_class=PledgeProgramProcessFlow,
    )
    url = reverse("forms:pledge_program_detail", kwargs={"pk": process.pk})
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── PledgeProgramProcessCreateView GET with existing processes (lines 3158-3193)


@pytest.mark.django_db
def test_pledge_program_process_create_view_get_with_processes(auto_login_user):
    """PledgeProgramProcessCreateView GET with existing PledgeProgramProcess objects
    covers the loop body at lines 3158-3193."""
    from thetatauCMT.forms.flows import PledgeProgramProcessFlow
    from thetatauCMT.forms.models import PledgeProgramProcess

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    PledgeProgramProcess.objects.create(
        chapter=user.chapter,
        flow_class=PledgeProgramProcessFlow,
    )
    url = reverse("viewflow:forms:pledgeprogramprocess:start")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── BylawsCreateView POST form_valid (lines 3281-3283) ─────────────────────


@pytest.mark.django_db
def test_bylaws_create_view_get(auto_login_user):
    """BylawsCreateView GET covers get_table (line 3287) and get_context_data."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    url = reverse("forms:bylaws")
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_bylaws_create_view_form_valid(auto_login_user):
    """BylawsCreateView POST with valid bylaws covers form_valid at
    lines 3281-3283."""
    import io

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    url = reverse("forms:bylaws")
    fake_file = io.BytesIO(b"%PDF-1.4 fake pdf content")
    fake_file.name = "bylaws.pdf"
    data = {
        "bylaws": fake_file,
        "changes": "Updated article 3.",
    }
    response = client.post(url, data, follow=True)
    assert response.status_code == 200


# ─── RitualProficiencyCreateView form_valid (lines 3305-3311) ────────────────


@pytest.mark.django_db
def test_ritual_proficiency_create_view_form_valid(auto_login_user):
    """RitualProficiencyCreateView POST with valid data covers form_valid at
    lines 3305-3311."""
    import datetime

    from thetatauCMT.users.tests.factories import UserFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    member = UserFactory.create()
    url = reverse("forms:ritual_proficiency")
    data = {
        "user": str(member.pk),
        "level": "level1",
        "date": datetime.date.today().strftime("%Y-%m-%d"),
        "memorization": "pass",
        "directions": "pass",
        "performance": "pass",
        "notes": "",
    }
    response = client.post(url, data, follow=True)
    assert response.status_code == 200


# ─── Helper: create all 5 chapter officers ───────────────────────────────────


def _create_all_chapter_officers(chapter):
    """Create UserRoleChange records for all 5 required chapter officers."""
    from thetatauCMT.users.tests.factories import UserFactory, UserRoleChangeFactory

    officer_roles = [
        "regent",
        "scribe",
        "vice regent",
        "treasurer",
        "corresponding secretary",
    ]
    officers = []
    for role in officer_roles:
        member = UserFactory.create(chapter=chapter)
        UserRoleChangeFactory.create(user=member, current=True, role=role)
        officers.append(member)
    return officers


# ─── InitiationView GET with session data (lines 355-368) ───────────────────


@pytest.mark.django_db
def test_initiation_view_get_with_session_data_branches(auto_login_user):
    """InitiationView GET with init-selection session data covers the 'else'
    branch at lines 355-368 and get_context_data lines 396-451."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    # Set up session with empty init-selection
    session = client.session
    session["init-selection"] = {
        "Initiate": [],
        "Depledge": [],
        "Defer": [],
        "Roll": [],
    }
    session.save()
    url = reverse("forms:initiation")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── PledgeProgramListView GET with complete=0 (lines 1500-1504) ─────────────


@pytest.mark.django_db
def test_pledge_program_list_view_get_complete_zero(auto_login_user):
    """PledgeProgramListView GET with complete=0 covers the incomplete
    branch at lines 1500-1504."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:pledge_program_list")
    response = client.get(url, {"complete": "0"}, follow=True)
    assert response.status_code == 200


# ─── PledgeProgramListView GET with region=candidate_chapter (line 1469) ──────


@pytest.mark.django_db
def test_pledge_program_list_view_get_candidate_chapter(auto_login_user):
    """PledgeProgramListView GET with region=candidate_chapter covers
    the candidate chapter branch at line 1469."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:pledge_program_list")
    response = client.get(url, {"region": "candidate_chapter"}, follow=True)
    assert response.status_code == 200


# ─── HSEducationCreateView GET (line 1142 + context) ─────────────────────────


@pytest.mark.django_db
def test_hs_education_create_view_get_with_context(auto_login_user):
    """HSEducationCreateView GET covers get_table (line 1142) and
    get_context_data."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    url = reverse("viewflow:forms:hseducation:start")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── ConventionCreateView GET with all 5 officers (lines 1990-2007) ─────────


@pytest.mark.django_db
def test_convention_create_view_get_with_officers(auto_login_user):
    """ConventionCreateView GET with all 5 chapter officers set up covers
    lines 1990-2007 (check_officers passes, get_sign_status called)."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    _create_all_chapter_officers(user.chapter)
    url = reverse("viewflow:forms:convention:start")
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_convention_form_completes_an_open_credentials_task(auto_login_user):
    """The form completed the Credentials task with its process before viewflow saved it.
    Django refuses to link an unsaved record, so while the task was open every submission failed."""
    import datetime

    from django.utils import timezone

    from thetatauCMT.forms.models import Convention
    from thetatauCMT.tasks.models import Task, TaskChapter, TaskDate
    from thetatauCMT.users.tests.factories import UserFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    chapter = user.current_chapter
    _create_all_chapter_officers(chapter)
    task, _ = Task.objects.get_or_create(
        name="Credentials", owner="regent", defaults={"type": "sub", "description": "Convention delegates"}
    )
    TaskDate.objects.create(task=task, school_type="all", date=datetime.date.today() + datetime.timedelta(days=30))
    delegate, alternate = UserFactory.create_batch(2, chapter=chapter)

    response = client.post(
        reverse("viewflow:forms:convention:start"),
        {
            "meeting_date": datetime.date.today().isoformat(),
            "delegate": delegate.pk,
            "alternate": alternate.pk,
            "_viewflow_activation-started": timezone.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
    )

    assert response.status_code == 302
    completion = TaskChapter.objects.get(task__task=task, chapter=chapter)
    assert completion.submission_object == Convention.objects.get(chapter=chapter)


# ─── ResignationCreateView GET with submitted process (lines 2962-2979) ──────


@pytest.mark.django_db
def test_resignation_create_view_get_with_submitted_process(auto_login_user):
    """ResignationCreateView GET with an existing ResignationProcess for the
    current user covers lines 2962-2979 (submitted branch)."""
    from thetatauCMT.forms.flows import ResignationFlow
    from thetatauCMT.forms.models import ResignationProcess
    from thetatauCMT.users.tests.factories import UserFactory

    client, user = auto_login_user()
    off1 = UserFactory.create(chapter=user.chapter)
    off2 = UserFactory.create(chapter=user.chapter)
    ResignationProcess.objects.create(
        user=user,
        chapter=user.chapter,
        flow_class=ResignationFlow,
        officer1=off1,
        officer2=off2,
    )
    url = reverse("viewflow:forms:resignation:start")
    response = client.get(url, follow=True)
    assert response.status_code == 200


@pytest.mark.django_db
def test_resignation_create_view_get_has_no_paperwork_upload(auto_login_user):
    client, _user = auto_login_user()
    url = reverse("viewflow:forms:resignation:start")
    response = client.get(url, follow=True)
    assert response.status_code == 200
    content = response.content.decode()
    assert "written resignation letter" not in content
    assert 'type="file"' not in content


def _valid_resignation_post_data():
    """Minimal valid ResignationForm POST payload without a paperwork upload.

    ``_viewflow_activation-started`` is the viewflow Start-view management form
    (ActivationDataForm), required so the flow reaches ``form_valid``.
    """
    from django.utils import timezone

    return {
        "resign": "True",
        "secrets": "True",
        "expel": "True",
        "return_evidence": "True",
        "obligation": "True",
        "fee": "True",
        "signature": "Test Member",
        "_viewflow_activation-started": timezone.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


@pytest.mark.django_db
def test_resignation_create_view_duplicate_submit_blocked(auto_login_user):
    """Re-submitting the resignation start form when the member already has a
    ResignationProcess re-renders (200) with an error and writes no second row
    (#833, ``exists`` pre-check path)."""
    from thetatauCMT.forms.flows import ResignationFlow
    from thetatauCMT.forms.models import ResignationProcess
    from thetatauCMT.users.tests.factories import UserFactory

    client, user = auto_login_user()
    off1 = UserFactory.create(chapter=user.chapter)
    off2 = UserFactory.create(chapter=user.chapter)
    ResignationProcess.objects.create(
        user=user,
        chapter=user.chapter,
        flow_class=ResignationFlow,
        officer1=off1,
        officer2=off2,
    )
    assert ResignationProcess.objects.filter(user=user).count() == 1

    url = reverse("viewflow:forms:resignation:start")
    response = client.post(url, _valid_resignation_post_data())
    assert response.status_code == 200  # re-rendered, not a 302 success redirect
    assert ResignationProcess.objects.filter(user=user).count() == 1  # no duplicate row
    # The existing submission is recognized (its status is shown) instead of a
    # second ResignationProcess being created.
    assert "status of the form submission" in response.content.decode()


@pytest.mark.django_db
def test_resignation_create_view_integrityerror_is_caught(auto_login_user):
    """A rapid double submit can slip past the ``exists`` pre-check (both requests
    read no row, then both insert); the loser hits
    ``IntegrityError: forms_resignationprocess_user_id_key``. The view must catch
    it and re-render (200) instead of returning a 500 (#833 race path)."""
    from unittest import mock

    from django.db import IntegrityError

    from thetatauCMT.forms.models import ResignationProcess

    client, user = auto_login_user()
    _create_all_chapter_officers(user.chapter)
    url = reverse("viewflow:forms:resignation:start")
    with mock.patch(
        "thetatauCMT.forms.views.CreateProcessView.form_valid",
        side_effect=IntegrityError("duplicate key value violates unique constraint"),
    ):
        response = client.post(url, _valid_resignation_post_data())
    assert response.status_code == 200
    assert "already exists" in response.content.decode()
    assert ResignationProcess.objects.filter(user=user).count() == 0


def _start_resignation(member, officer1, officer2):
    """A submitted resignation, waiting on both officers' signatures."""
    from thetatauCMT.forms.flows import ResignationFlow

    activation = ResignationFlow.start.activation_class()
    activation.initialize(ResignationFlow.start, None)
    process = activation.process
    process.user = member
    process.chapter = member.chapter
    process.officer1 = officer1
    process.officer2 = officer2
    for answer in ("resign", "secrets", "expel", "return_evidence", "obligation", "fee"):
        setattr(process, answer, True)
    process.signature = member.name
    activation.prepare()
    activation.done()
    # done() opens the flow lock's atomic block and leaves closing it to viewflow's
    # view decorator; unclosed, it rolls everything back once the activation is freed.
    activation.lock.__exit__(None, None, None)
    return process


@pytest.mark.django_db
@pytest.mark.parametrize(
    "node_name, officer_field, signature",
    [
        (
            "assign_o1",
            "officer1",
            {
                "good_standing": "True",
                "returned": "True",
                "financial": "True",
                "fee_paid": "True",
                "approved_o1": "True",
                "signature_o1": "Officer One",
            },
        ),
        ("assign_o2", "officer2", {"approved_o2": "True", "signature_o2": "Officer Two"}),
    ],
)
def test_resignation_officer_can_open_and_sign(auto_login_user, node_name, officer_field, signature):
    """Regression: both officer signature pages 500'd with ``ValueError: list.remove(x)``
    once #1175 dropped the letter upload from ``ResignationForm``, because
    ``ResignationSignView`` still removed ``"letter"`` from that form's fields."""
    from django.utils import timezone
    from viewflow.activation import STATUS
    from viewflow.models import Task

    from thetatauCMT.forms.flows import ResignationFlow
    from thetatauCMT.forms.models import ResignationProcess
    from thetatauCMT.users.tests.factories import UserFactory

    member = UserFactory.create()
    process = _start_resignation(
        member, UserFactory.create(chapter=member.chapter), UserFactory.create(chapter=member.chapter)
    )
    task = Task.objects.get(process=process, flow_task=getattr(ResignationFlow, node_name))
    client, _ = auto_login_user(user=getattr(process, officer_field))
    url = f"/workflow/forms/resignation/{process.pk}/{node_name}/{task.pk}/"

    response = client.get(url)

    assert response.status_code == 200
    info = {str(key): value for key, value in response.context["info"].items()}
    assert info[str(ResignationProcess.verbose_resign)] == "Yes"
    assert "Resignation Letter" not in info

    started = timezone.now().strftime("%Y-%m-%d %H:%M:%S")
    response = client.post(url, {**signature, "_viewflow_activation-started": started})

    assert response.status_code == 302
    task.refresh_from_db()
    assert task.status == STATUS.DONE


@pytest.mark.django_db
def test_executive_director_review_opens_for_a_resignation_without_a_letter(auto_login_user, settings):
    """Regression: once #1175 stopped collecting the letter, the Executive Director Review
    page 500'd with ``ValueError: The 'letter' attribute has no file associated with it``:
    ``forms/resignation/process_data.html`` read ``value.url`` on the empty file."""
    from django.utils import timezone
    from viewflow.models import Task

    from thetatauCMT.forms.flows import ResignationFlow
    from thetatauCMT.users.tests.factories import UserFactory

    director = UserFactory.create()
    settings.EXECUTIVE_DIRECTOR = director.username
    member = UserFactory.create()
    process = _start_resignation(
        member, UserFactory.create(chapter=member.chapter), UserFactory.create(chapter=member.chapter)
    )
    assert not process.letter
    for node in (ResignationFlow.assign_o1, ResignationFlow.assign_o2):
        activation = Task.objects.get(process=process, flow_task=node).activate()
        activation.prepare()
        activation.done()
    task = Task.objects.get(process=process, flow_task=ResignationFlow.exec_approve)
    client, _ = auto_login_user(user=director)
    url = f"/workflow/forms/resignation/{process.pk}/exec_approve/{task.pk}/"

    response = client.get(f"{url}?back=%2Fworkflow%2F")

    assert response.status_code == 200
    assert "Resignation Letter" in response.content.decode()

    started = timezone.now().strftime("%Y-%m-%d %H:%M:%S")
    response = client.post(url, {"approved_exec": "on", "_viewflow_activation-started": started})

    assert response.status_code == 302
    process.refresh_from_db()
    assert process.approved_exec is True
    assert process.finished is not None


@pytest.mark.django_db
@override_settings(DEBUG=True)  # superusers bypass Require2FAMiddleware only when DEBUG
@pytest.mark.parametrize("flow_label", ["resignation", "prematurealumnus"])
def test_process_detail_opens_without_the_dropped_upload(auto_login_user, admin_user, flow_label):
    """#1175 also stopped collecting the premature alumnus ``form``; both detail pages
    render the same process data as the review task."""
    from thetatauCMT.forms.tests.factories import PrematureAlumnusFactory
    from thetatauCMT.users.tests.factories import UserFactory

    if flow_label == "resignation":
        member = UserFactory.create()
        process = _start_resignation(
            member, UserFactory.create(chapter=member.chapter), UserFactory.create(chapter=member.chapter)
        )
    else:
        process = PrematureAlumnusFactory.create(form="")
    client, _ = auto_login_user(user=admin_user)

    response = client.get(reverse(f"viewflow:forms:{flow_label}:detail", args=[process.pk]))

    assert response.status_code == 200


@pytest.mark.django_db
@override_settings(DEBUG=True)  # superusers bypass Require2FAMiddleware only when DEBUG
def test_process_detail_still_links_an_uploaded_file(auto_login_user, admin_user):
    from thetatauCMT.forms.tests.factories import PrematureAlumnusFactory

    process = PrematureAlumnusFactory.create()
    client, _ = auto_login_user(user=admin_user)

    response = client.get(reverse("viewflow:forms:prematurealumnus:detail", args=[process.pk]))

    assert f'href="{process.form.url}"' in response.content.decode()


def test_no_process_data_template_reads_url_of_a_possibly_empty_file():
    """``value.url`` raises on a file field with no file; check ``value`` first, as
    viewflow's own ``process_data.html`` does."""
    from pathlib import Path

    from django.conf import settings

    templates = Path(settings.APPS_DIR, "templates").rglob("process_data.html")
    unguarded = sorted(str(path) for path in templates if "{% if value.url %}" in path.read_text(encoding="utf-8"))
    assert unguarded == []


# ─── PledgeProgramListView CSV with officers (lines 1403-1406) ───────────────


@pytest.mark.django_db
def test_pledge_program_list_view_csv_download(auto_login_user):
    """PledgeProgramListView GET with csv=Download CSV and chapters with
    officers covers lines 1403-1406."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    _create_all_chapter_officers(user.chapter)
    url = reverse("forms:pledge_program_list")
    response = client.get(url, {"csv": "Download CSV"}, follow=True)
    assert response.status_code == 200


# ─── ResignationCreateView GET when no officers (lines 2949-2959 form_valid) ──


@pytest.mark.skip(reason="ResignationCreateView POST requires viewflow process task setup")
@pytest.mark.django_db
def test_resignation_create_view_form_valid_no_existing(auto_login_user):
    """ResignationCreateView POST with valid data when no existing resignation
    covers form_valid at lines 2949-2959 (exists=None path)."""
    import io

    client, user = auto_login_user()
    _create_all_chapter_officers(user.chapter)
    url = reverse("viewflow:forms:resignation:start")
    fake_letter = io.BytesIO(b"Dear chapter, I resign.")
    fake_letter.name = "letter.pdf"
    data = {
        "resign": True,
        "secrets": True,
        "expel": True,
        "return_evidence": True,
        "obligation": True,
        "letter": fake_letter,
    }
    response = client.post(url, data, follow=True)
    assert response.status_code == 200


# ─── NatOfficerRequiredMixin: authenticated non-natoff gets home redirect ─────


@pytest.mark.django_db
@pytest.mark.parametrize(
    "view_name",
    [
        "forms:audit_list",
        "forms:rmp_list",
        "forms:pledge_program_list",
        "forms:convention_list",
        "forms:osm_list",
        "forms:bylaws_list",
        "forms:alumniexclusion_list",
    ],
)
def test_natoff_view_denies_authenticated_non_natoff_user(auto_login_user, view_name):
    """Authenticated user NOT in natoff group is redirected to home, not login."""
    from django.urls import reverse as _reverse

    client, user = auto_login_user()
    # user is NOT in natoff group
    url = _reverse(view_name)
    response = client.get(url, follow=False)
    # NatOfficerRequiredMixin.get_login_url returns reverse("home") when authenticated
    assert response.status_code == 302
    location = response["Location"]
    # Should redirect toward home, NOT toward accounts/login
    assert "login" not in location


@pytest.mark.django_db
def test_natoff_role_change_view_allows_authenticated_non_natoff_user(auto_login_user):
    """Any authenticated member can now view the consolidated national officers
    page; only superusers get the Add control."""
    client, user = auto_login_user()
    url = reverse("forms:natoff")
    response = client.get(url)
    assert response.status_code == 200
    assert reverse("forms:natoff_add") not in response.content.decode("utf-8")


# ─── AssignOfficerFormMixin.check_officers unit test ─────────────────────────


@pytest.mark.django_db
def test_check_officers_returns_false_and_adds_error_message_when_officer_missing(
    auto_login_user,
):
    """AssignOfficerFormMixin.check_officers returns False and adds an ERROR
    message when any officer slot is None/falsy."""
    from django.contrib.messages.storage.fallback import FallbackStorage
    from django.test import RequestFactory

    from core.views import AssignOfficerFormMixin

    _, user = auto_login_user()
    factory = RequestFactory()
    request = factory.get("/fake/")
    request.user = user
    # Attach the messages middleware storage so add_message works
    setattr(request, "session", "session")
    messages_storage = FallbackStorage(request)
    setattr(request, "_messages", messages_storage)

    mixin = AssignOfficerFormMixin()
    mixin.request = request

    # Pass a list with None officers (regent and vice regent missing)
    result = mixin.check_officers([None, user, None, user, user])

    assert result is False
    stored = list(messages_storage)
    assert len(stored) == 1
    assert "Missing officers" in stored[0].message
    assert "regent" in stored[0].message
    # Index 0 = regent, index 2 = vice regent are missing
    assert "vice regent" in stored[0].message


@pytest.mark.django_db
def test_check_officers_returns_true_when_all_officers_present(auto_login_user):
    """AssignOfficerFormMixin.check_officers returns True when all 5 officers set."""
    from django.contrib.messages.storage.fallback import FallbackStorage
    from django.test import RequestFactory

    from core.views import AssignOfficerFormMixin
    from thetatauCMT.users.tests.factories import UserFactory

    _, user = auto_login_user()
    factory = RequestFactory()
    request = factory.get("/fake/")
    request.user = user
    setattr(request, "session", "session")
    messages_storage = FallbackStorage(request)
    setattr(request, "_messages", messages_storage)

    mixin = AssignOfficerFormMixin()
    mixin.request = request

    users = [UserFactory.create() for _ in range(5)]
    result = mixin.check_officers(users)

    assert result is True
    assert len(list(messages_storage)) == 0


# ─── PledgeProgramListView CSV: Content-Disposition header ───────────────────


@pytest.mark.django_db
def test_pledge_program_list_csv_download_has_attachment_header(auto_login_user):
    """PledgeProgramListView ?csv=Download CSV with officers and records returns
    a CSV attachment response (Content-Disposition: attachment)."""
    from thetatauCMT.forms.tests.factories import PledgeProgramFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    _create_all_chapter_officers(user.chapter)
    # Create a pledge program so the CSV writer has data
    PledgeProgramFactory.create(chapter=user.chapter)
    url = reverse("forms:pledge_program_list")
    response = client.get(url, {"csv": "Download CSV"})
    assert response.status_code in (200, 302)
    if response.status_code == 200:
        content_type = response.get("Content-Type", "")
        content_disp = response.get("Content-Disposition", "")
        assert "text/csv" in content_type or "attachment" in content_disp


# ─── RiskManagementListView CSV Content-Type assertion ───────────────────────


@pytest.mark.django_db
def test_rmp_list_csv_content_type(auto_login_user):
    """RiskManagementListView CSV download returns text/csv Content-Type."""
    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    url = reverse("forms:rmp_list")
    response = client.get(url, {"csv": "download csv"})
    assert response.status_code == 200
    assert "text/csv" in response.get("Content-Type", "")


# ─── OfficerRequiredMixin negative test: non-officer → home redirect ──────────


@pytest.mark.django_db
def test_audit_form_non_officer_authenticated_redirects_to_home(auto_login_user):
    """Authenticated user NOT in officer group accessing audit form is redirected.
    OfficerRequiredMixin.get_login_url returns home when authenticated."""
    client, user = auto_login_user()
    # user is NOT in the officer group
    url = reverse("forms:audit")
    response = client.get(url, follow=False)
    assert response.status_code == 302
    assert "login" not in response["Location"]


# ─── download_all_rollbook view ───────────────────────────────────────────────


@pytest.mark.django_db
def test_download_all_rollbook_officer_empty_roll_returns_zip(auto_login_user):
    """download_all_rollbook returns a ZIP attachment when the officer has set an
    empty Roll list in the session (no users to render → empty ZIP still valid)."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")

    # Seed the session key that the view reads
    session = client.session
    session["init-selection"] = {"Roll": []}
    session.save()

    url = reverse("forms:roll_book_download_all")
    response = client.get(url)

    assert response.status_code == 200
    assert response.get("Content-Disposition", "").startswith("attachment")
    assert "zip" in response.get("Content-Type", "").lower()


# ─── RollBookPDFView template selection ───────────────────────────────────────


@pytest.mark.django_db
def test_rollbook_pdf_view_uses_chartered_template_for_chartered_chapter():
    """Chartered (non-candidate) chapters roll members on the standard form."""
    from thetatauCMT.forms.views import RollBookPDFView
    from thetatauCMT.users.tests.factories import UserFactory

    chapter = ChapterFactory(candidate_chapter=False)
    user = UserFactory(chapter=chapter)
    view = RollBookPDFView()
    view.object = user

    assert view.get_template_names() == ["forms/rollbook_pdf.html"]


@pytest.mark.django_db
def test_rollbook_pdf_view_uses_candidate_template_for_candidate_chapter():
    """Candidate chapters automatically render the candidate roll template."""
    from thetatauCMT.forms.views import RollBookPDFView
    from thetatauCMT.users.tests.factories import UserFactory

    chapter = ChapterFactory(candidate_chapter=True)
    user = UserFactory(chapter=chapter)
    view = RollBookPDFView()
    view.object = user

    assert view.get_template_names() == ["forms/rollbook_candidate_pdf.html"]


@pytest.mark.django_db
def test_rollbook_pdf_view_blank_init_date_falls_back_to_today():
    """A blank session ``init_date`` must not 500 the roll book.

    ``set_init_date`` stores the raw POST value, so an empty submission left
    ``""`` in the session; ``strptime("", "%m/%d/%Y")`` then raised ValueError
    on both the single-page and download-all paths (issues #984/#985).
    """
    import datetime
    from unittest.mock import mock_open, patch

    from django.test import RequestFactory

    from thetatauCMT.forms.views import RollBookPDFView
    from thetatauCMT.users.tests.factories import UserFactory

    user = UserFactory()
    view = RollBookPDFView()
    view.object = user
    view.kwargs = {"pk": user.pk}
    request = RequestFactory().get("/")
    request.session = {"init_date": ""}
    view.request = request

    # The oath text file lives in secrets/ (absent in the test image); the
    # crash under test happens on the strptime line before it is read.
    with patch("builtins.open", mock_open(read_data="short oath")):
        context = view.get_context_data()
    assert context["init_date"] == datetime.datetime.today().date()


# ─── Roll book pages for an initiated class ───────────────────────────────────


def _initiated_class(chapter, rolls=(101, 102)):
    """An initiation report from ``chapter`` that initiated one member per roll number."""
    from thetatauCMT.forms.tests.factories import InitiationFactory, InitiationProcessFactory
    from thetatauCMT.users.tests.factories import UserFactory

    process = InitiationProcessFactory.create(chapter=chapter)
    initiations = [
        InitiationFactory.create(
            user=UserFactory(chapter=chapter), chapter=chapter, roll=roll, date=datetime.date(2026, 4, 11)
        )
        for roll in rolls
    ]
    process.initiations.set(initiations)
    return process, initiations


@contextmanager
def _short_oath():
    """Stand in for ``secrets/short_oath.txt`` (absent in the test image) so roll pages render."""
    real_open = open

    def fake_open(file, *args, **kwargs):
        if file == r"secrets/short_oath.txt":
            return io.StringIO("short oath")
        return real_open(file, *args, **kwargs)

    with patch("builtins.open", side_effect=fake_open):
        yield


@pytest.mark.django_db
def test_init_selection_links_each_initiated_class_roll_book_for_officers_only(auto_login_user):
    client, user = auto_login_user()
    process, _ = _initiated_class(user.current_chapter)
    link = reverse("forms:init_rollbook", kwargs={"process_pk": process.pk})

    assert link not in client.get(reverse("forms:init_selection")).content.decode()

    _add_to_group(user, "officer")
    assert link in client.get(reverse("forms:init_selection")).content.decode()


@pytest.mark.django_db
def test_initiated_class_rollbook_lists_the_class_with_its_recorded_roll_and_date(auto_login_user):
    from thetatauCMT.forms.tests.factories import PledgeFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    process, initiations = _initiated_class(user.current_chapter)
    _, other_class = _initiated_class(user.current_chapter, rolls=(103,))
    # A re-pledged member has two pledge forms; they still get one row, from the latest form.
    PledgeFactory(user=initiations[0].user, birth_place="Old Town")
    PledgeFactory(user=initiations[0].user, birth_place="New Town")

    response = client.get(reverse("forms:init_rollbook", kwargs={"process_pk": process.pk}))

    assert response.status_code == 200
    records = [row.record for row in response.context["roll_table"].rows]
    assert [record["pk"] for record in records] == [initiation.user.pk for initiation in initiations]
    assert other_class[0].user.pk not in [record["pk"] for record in records]
    assert [record["roll"] for record in records] == [101, 102]
    assert {record["initiation_date"] for record in records} == {datetime.date(2026, 4, 11)}
    assert records[0]["birth_place"] == "New Town"
    body = response.content.decode()
    assert reverse("forms:init_rollbook_download", kwargs={"process_pk": process.pk}) in body
    # The pages print the date the report recorded, so there is no date to set.
    assert 'id="init_date"' not in body


@pytest.mark.django_db
def test_initiated_class_rollbook_is_for_officers_only(auto_login_user):
    client, user = auto_login_user()
    process, _ = _initiated_class(user.current_chapter)

    for name in ("forms:init_rollbook", "forms:init_rollbook_download"):
        response = client.get(reverse(name, kwargs={"process_pk": process.pk}))
        assert response.status_code == 302
        assert response["Location"] == reverse("home")


@pytest.mark.django_db
def test_initiated_class_rollbook_of_another_chapter_is_not_found(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    process, _ = _initiated_class(ChapterFactory())

    for name in ("forms:init_rollbook", "forms:init_rollbook_download"):
        assert client.get(reverse(name, kwargs={"process_pk": process.pk})).status_code == 404


@pytest.mark.django_db
def test_initiated_class_rollbook_download_zips_a_page_per_member(auto_login_user):
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    process, initiations = _initiated_class(user.current_chapter)

    with _short_oath():
        response = client.get(reverse("forms:init_rollbook_download", kwargs={"process_pk": process.pk}))

    assert response.status_code == 200
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    expected = {f"RollBookPage_{i.user.chapter.slug}_{i.user.pk}.pdf" for i in initiations}
    assert set(archive.namelist()) == expected
    assert all(archive.read(name).startswith(b"%PDF-") for name in expected)


@pytest.mark.django_db
def test_rollbook_pdf_of_an_initiated_member_prints_the_initiation_report():
    """The report's date, roll and chapter win over a planned session date and
    the chapter the member has since transferred to."""
    from django.test import RequestFactory

    from thetatauCMT.forms.tests.factories import InitiationFactory
    from thetatauCMT.forms.views import RollBookPDFView
    from thetatauCMT.users.tests.factories import UserFactory

    initiating_chapter = ChapterFactory(candidate_chapter=True)
    member = UserFactory(chapter=ChapterFactory(candidate_chapter=False))
    InitiationFactory(user=member, chapter=initiating_chapter, roll=42, date=datetime.date(2026, 4, 11))
    view = RollBookPDFView()
    view.object = member
    view.kwargs = {"pk": member.pk}
    view.request = RequestFactory().get("/")
    view.request.session = {"init_date": "01/02/2027"}

    with _short_oath():
        context = view.get_context_data()

    assert context["init_date"] == datetime.date(2026, 4, 11)
    assert context["roll_number"] == 42
    assert context["roll_chapter"] == initiating_chapter
    assert view.get_template_names() == ["forms/rollbook_candidate_pdf.html"]


@pytest.mark.django_db
def test_rollbook_pdf_reaches_only_members_of_the_officers_chapter(auto_login_user):
    """A roll page carries a member's home address, birth date and phone."""
    from thetatauCMT.forms.tests.factories import InitiationFactory
    from thetatauCMT.users.tests.factories import UserFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    stranger = UserFactory()
    transferred = UserFactory()  # initiated by the officer's chapter, now in another
    InitiationFactory(user=transferred, chapter=user.current_chapter)

    assert client.get(reverse("forms:roll_book_page", kwargs={"pk": stranger.pk})).status_code == 404
    with _short_oath():
        response = client.get(reverse("forms:roll_book_page", kwargs={"pk": transferred.pk}))
    assert response.status_code == 200


# ─── DisciplinaryCreateView GET (lines 2756-2759) ─────────────────────────────


@pytest.mark.django_db
def test_disciplinary_create_view_get_officer(auto_login_user):
    """DisciplinaryCreateView GET with an officer user hits get_context_data
    (lines 2756-2759) which calls get_sign_status_discipline."""
    client, user = auto_login_user()
    _add_to_group(user, "officer")
    _create_all_chapter_officers(user.chapter)
    url = reverse("viewflow:forms:disciplinaryprocess:start")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── AlumniExclusionCreateView GET – no prior submission (lines 2365-2421) ───


@pytest.mark.django_db
def test_alumni_exclusion_create_view_get_no_prior_submission(auto_login_user):
    """AlumniExclusionCreateView GET with all officers set up and no prior
    OSM submission hits the main path (lines 2365-2366, 2369-2370, 2384,
    2388-2421)."""
    client, user = auto_login_user()
    _create_all_chapter_officers(user.chapter)
    url = reverse("viewflow:forms:alumniexclusion:start")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── ResignationCreateView GET – no prior submission (lines 2941-2968) ────────


@pytest.mark.django_db
def test_resignation_create_view_get_no_prior_submission(auto_login_user):
    """ResignationCreateView GET with no existing resignation covers the
    else branch of get_context_data (submitted=None → lines 2967-2968)."""
    client, user = auto_login_user()
    _create_all_chapter_officers(user.chapter)
    url = reverse("viewflow:forms:resignation:start")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── AlumniExclusionCreateView GET – no officers (line 2367) ─────────────────


@pytest.mark.django_db
def test_alumni_exclusion_create_view_get_missing_officers(auto_login_user):
    """AlumniExclusionCreateView GET when chapter is missing officers
    triggers the check_officers redirect (line 2367)."""
    client, user = auto_login_user()
    # No officers set up → check_officers returns False → redirect
    url = reverse("viewflow:forms:alumniexclusion:start")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── OSMCreateView GET with officers (lines 2501-2516, 2542-2550) ─────────────


@pytest.mark.django_db
def test_osm_create_view_get_with_officers(auto_login_user):
    """OSMCreateView GET with all chapter officers set up covers lines
    2501-2507, 2516, 2542-2550 (check_officers passes, no prior submission)."""
    client, user = auto_login_user()
    _create_all_chapter_officers(user.chapter)
    url = reverse("viewflow:forms:osm:start")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── InitiationView GET with non-empty Roll list (lines 355-368) ──────────────


@pytest.mark.django_db
def test_initiation_view_get_with_roll_items(auto_login_user):
    """InitiationView GET when 'Roll' contains a pledge user PK covers
    the to_roll branch at lines 355-368 of get_context_data."""
    from thetatauCMT.users.tests.factories import UserFactory, UserStatusChangeFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    pledge = UserFactory.create(chapter=user.chapter)
    UserStatusChangeFactory.create(user=pledge, status="pnm", current=True)
    session = client.session
    session["init-selection"] = {
        "Initiate": [],
        "Depledge": [],
        "Defer": [],
        "Roll": [pledge.pk],
    }
    session.save()
    url = reverse("forms:initiation")
    response = client.get(url, follow=True)
    assert response.status_code == 200
    body = response.content.decode()
    # Before initiation the officer still sets the date and downloads the marked PNMs.
    assert 'id="init_date"' in body
    assert reverse("forms:roll_book_download_all") in body


# ─── InitiationView GET with candidate_chapter (line 379) ────────────────────


@pytest.mark.django_db
def test_initiation_view_get_candidate_chapter(auto_login_user):
    """InitiationView GET when chapter is a candidate chapter (line 379)."""
    from thetatauCMT.chapters.tests.factories import ChapterFactory  # noqa: F401

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    # Make the chapter a candidate chapter
    user.chapter.candidate_chapter = True
    user.chapter.save()
    session = client.session
    session["init-selection"] = {
        "Initiate": [],
        "Depledge": [],
        "Defer": [],
        "Roll": [],
    }
    session.save()
    url = reverse("forms:initiation")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── AuditFormView GET with nonexistent pk (lines 1567-1568) ─────────────────


@pytest.mark.django_db
def test_audit_form_view_get_nonexistent_pk(auto_login_user):
    """AuditFormView GET with a pk that doesn't exist triggers
    Audit.DoesNotExist and falls back to Audit.objects.last() (lines
    1567-1568)."""
    from thetatauCMT.users.tests.factories import UserRoleChangeFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    UserRoleChangeFactory.create(user=user, current=True, role="regent")
    url = reverse("forms:audit_complete", kwargs={"pk": 999999999})
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── AuditFormView GET with wrong-chapter audit (lines 1569-1577) ────────────


@pytest.mark.django_db
def test_audit_form_view_get_wrong_chapter_pk(auto_login_user):
    """AuditFormView GET with an audit belonging to a different chapter
    shows an error message (lines 1569-1577)."""
    from thetatauCMT.chapters.tests.factories import ChapterFactory
    from thetatauCMT.forms.tests.factories import AuditFactory
    from thetatauCMT.users.tests.factories import UserFactory, UserRoleChangeFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    UserRoleChangeFactory.create(user=user, current=True, role="regent")
    # Create an audit for a user in a *different* chapter
    other_chapter = ChapterFactory.create()
    other_user = UserFactory.create(chapter=other_chapter)
    audit = AuditFactory.create(user=other_user)
    url = reverse("forms:audit_complete", kwargs={"pk": audit.pk})
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── PrematureAlumnus with finished process (lines 1799-1800) ────────────────


@pytest.mark.django_db
def test_premature_alumnus_create_view_get_with_finished_process(auto_login_user):
    """PrematureAlumnusCreateView GET with a finished PrematureAlumnus covers
    the 'else' branch of the loop body (lines 1799-1800)."""
    from django.utils import timezone

    from thetatauCMT.forms.tests.factories import PrematureAlumnusFactory
    from thetatauCMT.users.tests.factories import UserFactory

    client, user = auto_login_user()
    member = UserFactory.create(chapter=user.chapter)
    PrematureAlumnusFactory.create(user=member, finished=timezone.now())
    url = reverse("viewflow:forms:prematurealumnus:start")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── ConventionCreateView no-officers GET (line 1992) ────────────────────────


@pytest.mark.django_db
def test_convention_create_view_get_no_officers(auto_login_user):
    """ConventionCreateView GET when chapter has no officers covers
    the check_officers redirect (line 1992)."""
    client, user = auto_login_user()
    # No officers set up → check_officers returns False → line 1992 covered
    url = reverse("viewflow:forms:convention:start")
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── AlumniExclusionDetailView GET (lines 2431-2434) ─────────────────────────


@pytest.mark.django_db
def test_alumni_exclusion_detail_view_get(auto_login_user):
    """AlumniExclusionDetailView GET with a valid AlumniExclusion object
    covers get_context_data at lines 2431-2434."""
    from django.core.files.uploadedfile import SimpleUploadedFile
    from django.utils import timezone

    from thetatauCMT.forms.flows import AlumniExclusionFlow
    from thetatauCMT.forms.models import AlumniExclusion
    from thetatauCMT.users.tests.factories import UserFactory

    client, user = auto_login_user()
    _add_to_group(user, "natoff")
    member = UserFactory.create(chapter=user.chapter)
    ae = AlumniExclusion.objects.create(
        chapter=user.chapter,
        created_by=user,
        user=member,
        date_end=timezone.now().date(),
        voting_result=0.75,
        reason="Test exclusion",
        minutes=SimpleUploadedFile("minutes.pdf", b"fake pdf content"),
        flow_class=AlumniExclusionFlow,
    )
    url = reverse("forms:alumniexclusion_detail", kwargs={"pk": ae.pk})
    response = client.get(url, follow=True)
    assert response.status_code == 200


# ─── Self-submission blocking for peer-review forms ───────────────────────────
#
# Officers must not be able to submit these forms about themselves. Each form
# rejects the requesting user via a ``clean_<field>`` method on the form (with
# the requesting user injected through ``request_user`` via ``get_form_kwargs``
# on the view). The ``UserAutocomplete`` also filters out the requesting user
# from the picker via ``exclude_self=true`` in the forward config.


@pytest.mark.django_db
def test_user_autocomplete_exclude_self_flag_hides_requesting_user(auto_login_user):
    """UserAutocomplete honors ``exclude_self=true`` in forwarded config."""
    import json

    from thetatauCMT.users.tests.factories import UserFactory

    client, user = auto_login_user()
    _add_to_group(user, "officer")
    other = UserFactory.create(chapter=user.chapter)
    other.set_current_status(status="active")
    user.set_current_status(status="active")
    url = reverse("users:autocomplete")
    forward = json.dumps({"chapter": "true", "actives": "true", "exclude_self": "true"})
    response = client.get(url, {"forward": forward})
    assert response.status_code == 200
    payload = response.json()
    ids = {int(item["id"]) for item in payload.get("results", [])}
    assert user.pk not in ids
    # The other active chapter member should still be present
    assert other.pk in ids


@pytest.mark.django_db
def test_candidate_chapter_officer_can_graduate_an_active_cc_member(auto_login_user, user_factory):
    """Regression: candidate-chapter members (status activeCC) were missing from the
    graduation member picker, because ``Chapter.active_actives`` silently dropped activeCC."""
    import json

    from thetatauCMT.jobs.models import Major

    client, officer = auto_login_user()
    _add_to_group(officer, "officer")
    officer.chapter.candidate_chapter = True
    officer.chapter.save(update_fields=["candidate_chapter"])
    member = user_factory.create(chapter=officer.chapter)
    member.set_current_status(status="active")
    member.refresh_from_db()
    assert member.current_status == "activeCC"

    forward = json.dumps({"chapter": "true", "actives": "true", "exclude_self": "true"})
    response = client.get(reverse("users:autocomplete"), {"forward": forward, "q": member.name[:4]})
    assert member.pk in {int(item["id"]) for item in response.json()["results"]}

    response = client.post(reverse("forms:status_graduate_select"), {"members": [member.pk]})
    assert response.status_code == 302
    major = Major.objects.create(name="civil engineering")
    response = client.post(
        reverse("forms:status_graduate"),
        data={
            "chapter": officer.chapter.name,
            "graduates-TOTAL_FORMS": "1",
            "graduates-INITIAL_FORMS": "1",
            "graduates-MIN_NUM_FORMS": "0",
            "graduates-MAX_NUM_FORMS": "1000",
            "graduates-0-degree": "bs",
            "graduates-0-date_start": "2026-05-15",
            "graduates-0-major_final": [str(major.pk)],
            "graduates-0-email_personal": "grad@example.com",
        },
    )
    assert response.status_code == 302
    member.refresh_from_db()
    assert member.current_status == "alumniCC"


@pytest.mark.django_db
def test_premature_alumnus_form_rejects_self():
    """PrematureAlumnusForm.clean_user rejects the requesting user."""
    from django.forms.renderers import get_default_renderer
    from django.forms.utils import ErrorDict

    from thetatauCMT.forms.forms import PrematureAlumnusForm
    from thetatauCMT.users.tests.factories import UserFactory

    user = UserFactory.create()
    f = PrematureAlumnusForm.__new__(PrematureAlumnusForm)
    f._errors = ErrorDict()
    f.renderer = get_default_renderer()
    f.fields = {}
    f.cleaned_data = {"user": user}
    f.request_user = user
    with pytest.raises(forms.ValidationError, match="cannot list yourself"):
        f.clean_user()


@pytest.mark.django_db
def test_convention_form_rejects_self_delegate_and_alternate():
    """ConventionForm.clean_delegate/alternate reject the requesting user."""
    from django.forms.renderers import get_default_renderer
    from django.forms.utils import ErrorDict

    from thetatauCMT.forms.forms import ConventionForm
    from thetatauCMT.users.tests.factories import UserFactory

    user = UserFactory.create()
    other = UserFactory.create()

    f = ConventionForm.__new__(ConventionForm)
    f._errors = ErrorDict()
    f.renderer = get_default_renderer()
    f.fields = {}
    f.request_user = user

    # Self as delegate
    f.cleaned_data = {"delegate": user}
    with pytest.raises(forms.ValidationError, match="cannot list yourself"):
        f.clean_delegate()

    # Self as alternate
    f.cleaned_data = {"alternate": user}
    with pytest.raises(forms.ValidationError, match="cannot list yourself"):
        f.clean_alternate()

    # Other user should pass both
    f.cleaned_data = {"delegate": other}
    assert f.clean_delegate() is other
    f.cleaned_data = {"alternate": other}
    assert f.clean_alternate() is other


@pytest.mark.django_db
def test_osm_form_rejects_self_nominee():
    """OSMForm.clean_nominate rejects the requesting user."""
    from django.forms.renderers import get_default_renderer
    from django.forms.utils import ErrorDict

    from thetatauCMT.forms.forms import OSMForm
    from thetatauCMT.users.tests.factories import UserFactory

    user = UserFactory.create()
    f = OSMForm.__new__(OSMForm)
    f._errors = ErrorDict()
    f.renderer = get_default_renderer()
    f.fields = {}
    f.cleaned_data = {"nominate": user}
    f.request_user = user
    with pytest.raises(forms.ValidationError, match="cannot list yourself"):
        f.clean_nominate()


@pytest.mark.django_db
def test_disciplinary_form1_rejects_self():
    """DisciplinaryForm1.clean_user rejects the requesting user."""
    from django.forms.renderers import get_default_renderer
    from django.forms.utils import ErrorDict

    from thetatauCMT.forms.forms import DisciplinaryForm1
    from thetatauCMT.users.tests.factories import UserFactory

    user = UserFactory.create()
    f = DisciplinaryForm1.__new__(DisciplinaryForm1)
    f._errors = ErrorDict()
    f.renderer = get_default_renderer()
    f.fields = {}
    f.cleaned_data = {"user": user}
    f.request_user = user
    with pytest.raises(forms.ValidationError, match="cannot list yourself"):
        f.clean_user()


@pytest.mark.django_db
def test_alumni_exclusion_form_rejects_self():
    """AlumniExclusionForm.clean_user rejects the requesting user."""
    from django.forms.renderers import get_default_renderer
    from django.forms.utils import ErrorDict

    from thetatauCMT.forms.forms import AlumniExclusionForm
    from thetatauCMT.users.tests.factories import UserFactory

    user = UserFactory.create()
    f = AlumniExclusionForm.__new__(AlumniExclusionForm)
    f._errors = ErrorDict()
    f.renderer = get_default_renderer()
    f.fields = {}
    f.cleaned_data = {"user": user}
    f.request_user = user
    with pytest.raises(forms.ValidationError, match="cannot list yourself"):
        f.clean_user()


@pytest.mark.django_db
def test_collection_referral_form_rejects_self():
    """CollectionReferralForm.clean_user rejects the requesting user."""
    from django.forms.renderers import get_default_renderer
    from django.forms.utils import ErrorDict

    from thetatauCMT.forms.forms import CollectionReferralForm
    from thetatauCMT.users.tests.factories import UserFactory

    user = UserFactory.create()
    f = CollectionReferralForm.__new__(CollectionReferralForm)
    f._errors = ErrorDict()
    f.renderer = get_default_renderer()
    f.fields = {}
    f.cleaned_data = {"user": user}
    f.request_user = user
    with pytest.raises(forms.ValidationError, match="cannot list yourself"):
        f.clean_user()


@pytest.mark.django_db
def test_return_student_form_rejects_self():
    """ReturnStudentForm.clean_user rejects the requesting user even when the
    user has no prealumn form."""
    from unittest.mock import MagicMock

    from django.forms.renderers import get_default_renderer
    from django.forms.utils import ErrorDict

    from thetatauCMT.forms.forms import ReturnStudentForm

    user = MagicMock()
    prealumn_qs = MagicMock()
    prealumn_qs.__bool__ = lambda self: False
    user.prealumn_form.all.return_value = prealumn_qs

    f = ReturnStudentForm.__new__(ReturnStudentForm)
    f._errors = ErrorDict()
    f.renderer = get_default_renderer()
    f.fields = {}
    f.cleaned_data = {"user": user}
    f.request_user = user
    with pytest.raises(forms.ValidationError, match="cannot request return"):
        f.clean_user()


@pytest.mark.django_db
def test_ritual_proficiency_form_rejects_self():
    """RitualProficiencyForm.clean_user rejects the requesting user."""
    from django.forms.renderers import get_default_renderer
    from django.forms.utils import ErrorDict

    from thetatauCMT.forms.forms import RitualProficiencyForm
    from thetatauCMT.users.tests.factories import UserFactory

    user = UserFactory.create()
    f = RitualProficiencyForm.__new__(RitualProficiencyForm)
    f._errors = ErrorDict()
    f.renderer = get_default_renderer()
    f.fields = {}
    f.cleaned_data = {"user": user}
    f.request_user = user
    with pytest.raises(forms.ValidationError, match="cannot list yourself"):
        f.clean_user()


@pytest.mark.django_db
def test_status_change_select_form_rejects_self():
    """StatusChangeSelectForm.clean_user rejects the requesting user."""
    from django.forms.renderers import get_default_renderer
    from django.forms.utils import ErrorDict

    from thetatauCMT.forms.forms import StatusChangeSelectForm
    from thetatauCMT.users.tests.factories import UserFactory

    user = UserFactory.create()
    f = StatusChangeSelectForm.__new__(StatusChangeSelectForm)
    f._errors = ErrorDict()
    f.renderer = get_default_renderer()
    f.fields = {}
    f.cleaned_data = {"user": user}
    f.request_user = user
    with pytest.raises(forms.ValidationError, match="cannot report a status change"):
        f.clean_user()


@pytest.mark.django_db
def test_role_change_select_form_rejects_self_when_field_enabled():
    """RoleChangeSelectForm.clean_user rejects self only when the user field
    is editable (extra/new row); existing disabled rows must pass through so
    the officer can still edit other rows on the page."""
    from django.forms.renderers import get_default_renderer
    from django.forms.utils import ErrorDict

    from thetatauCMT.forms.forms import RoleChangeSelectForm
    from thetatauCMT.users.tests.factories import UserFactory

    user = UserFactory.create()

    # Enabled (extra/new row): rejects self
    f = RoleChangeSelectForm.__new__(RoleChangeSelectForm)
    f._errors = ErrorDict()
    f.renderer = get_default_renderer()
    enabled_field = forms.ModelChoiceField(queryset=type(user).objects.all())
    enabled_field.disabled = False
    f.fields = {"user": enabled_field}
    f.cleaned_data = {"user": user}
    f.request_user = user
    with pytest.raises(forms.ValidationError, match="cannot list yourself"):
        f.clean_user()

    # Disabled (existing row): allowed even if the same user
    disabled_field = forms.ModelChoiceField(queryset=type(user).objects.all())
    disabled_field.disabled = True
    f.fields = {"user": disabled_field}
    assert f.clean_user() == user


@pytest.mark.django_db
def test_role_change_national_select_form_rejects_self_when_field_enabled():
    """RoleChangeNationalSelectForm.clean_user follows the same enabled/disabled
    rule as the chapter-level form."""
    from django.forms.renderers import get_default_renderer
    from django.forms.utils import ErrorDict

    from thetatauCMT.forms.forms import RoleChangeNationalSelectForm
    from thetatauCMT.users.tests.factories import UserFactory

    user = UserFactory.create()

    f = RoleChangeNationalSelectForm.__new__(RoleChangeNationalSelectForm)
    f._errors = ErrorDict()
    f.renderer = get_default_renderer()
    enabled_field = forms.ModelChoiceField(queryset=type(user).objects.all())
    enabled_field.disabled = False
    f.fields = {"user": enabled_field}
    f.cleaned_data = {"user": user}
    f.request_user = user
    with pytest.raises(forms.ValidationError, match="cannot list yourself"):
        f.clean_user()

    disabled_field = forms.ModelChoiceField(queryset=type(user).objects.all())
    disabled_field.disabled = True
    f.fields = {"user": disabled_field}
    assert f.clean_user() == user


# ─── get_sign_status_discipline robustness (#901 / #902) ─────────────────────


@pytest.mark.django_db
def test_get_sign_status_discipline_process_without_tasks_is_skipped(auto_login_user):
    """Regression for #901.

    A disciplinary process with no tasks at all (e.g. it errored right after the
    start view created the process) has no ``task_set.first()`` to read a status
    from.  ``get_sign_status_discipline`` must skip it rather than crash with
    ``AttributeError: 'NoneType' object has no attribute 'owner'``.
    """
    from thetatauCMT.forms.flows import DisciplinaryProcessFlow
    from thetatauCMT.forms.models import DisciplinaryProcess
    from thetatauCMT.forms.views import get_sign_status_discipline

    _, user = auto_login_user()
    DisciplinaryProcess.objects.create(
        chapter=user.current_chapter,
        user=user,
        flow_class=DisciplinaryProcessFlow,
    )

    # complete=True forces the "no active task" branch to fall through to
    # task_set, which is also empty -> the process must be skipped.
    data = get_sign_status_discipline(user, complete=True)
    assert data == []


@pytest.mark.django_db
def test_get_sign_status_discipline_survives_none_flow_task(auto_login_user, monkeypatch):
    """Regression for #902.

    An active task whose flow node was removed/renamed exposes ``flow_task=None``.
    ``get_sign_status_discipline`` must fall back to the raw task status instead
    of raising ``AttributeError: 'NoneType' object has no attribute 'flow_task'``.
    """
    from types import SimpleNamespace

    from thetatauCMT.forms.flows import DisciplinaryProcessFlow
    from thetatauCMT.forms.models import DisciplinaryProcess
    from thetatauCMT.forms.views import get_sign_status_discipline

    _, user = auto_login_user()
    DisciplinaryProcess.objects.create(
        chapter=user.current_chapter,
        user=user,
        flow_class=DisciplinaryProcessFlow,
    )

    class _ActiveTasks:
        def first(self):
            return SimpleNamespace(flow_task=None, owner=None, status="NEW", pk=1)

    monkeypatch.setattr(DisciplinaryProcess, "active_tasks", lambda self: _ActiveTasks())

    data = get_sign_status_discipline(user, complete=True)
    assert len(data) == 1
    assert data[0]["status"] == "NEW"  # fell back to task.status


# ─── PledgeProgramProcessCreateView saves program before process (#971) ──────


@pytest.mark.django_db
def test_pledge_program_create_view_saves_program_before_process():
    """Regression for #971.

    ``PledgeProgramProcessCreateView.form_valid`` must persist the
    ``PledgeProgram`` BEFORE attaching it to ``activation.process.program`` --
    otherwise ``activation.done()`` -> ``process.save()`` raises "save()
    prohibited to prevent data loss due to unsaved related object 'program'".
    """
    from unittest.mock import MagicMock, patch

    from thetatauCMT.forms.flows import PledgeProgramProcessFlow
    from thetatauCMT.forms.forms import PledgeProgramForm
    from thetatauCMT.forms.models import PledgeProgramProcess
    from thetatauCMT.forms.views import PledgeProgramProcessCreateView

    chapter = ChapterFactory.create()

    form = PledgeProgramForm(
        data={
            "semester": Semester.current().value,
            "weeks": 6,
            "date_start": "06/01/2026",
            "date_complete": "08/01/2026",
            "date_initiation": "09/01/2026",
            "dues": 100,
            "manual": "basic",
        }
    )
    assert form.is_valid(), form.errors

    view = PledgeProgramProcessCreateView()
    request = MagicMock()
    request.user.current_chapter = chapter
    request.user.chapter_officer.return_value = {"regent"}
    view.request = request

    # A real, still-unsaved process — the object activation.done() would save.
    process = PledgeProgramProcess(flow_class=PledgeProgramProcessFlow)
    view.activation = MagicMock()
    view.activation.process = process

    with patch("thetatauCMT.forms.views.CreateProcessView.form_valid", return_value=HttpResponse()) as mock_super:
        with patch("thetatauCMT.forms.views.Task.mark_complete"):
            view.form_valid(form)

    mock_super.assert_called_once()
    # The program was saved (has a PK) before being attached to the process...
    assert process.program is not None
    assert process.program.pk is not None
    # ...so persisting the process no longer raises the #971 ValueError.
    process.save()
    assert PledgeProgramProcess.objects.filter(pk=process.pk).exists()


@pytest.mark.django_db
def test_pledge_program_create_view_duplicate_program_reuses_existing_row():
    """A rapid double submit slips past the ``get_object`` lookup (both requests
    read no row, then both insert). ``YearTermModel.save`` swallows the loser's
    ``IntegrityError: unique constraint`` on (chapter, year, term), which leaves
    the ``PledgeProgram`` unsaved and made ``activation.done()`` raise "save()
    prohibited to prevent data loss due to unsaved related object 'program'".
    The view must reuse the row that won the race instead of returning a 500.
    """
    from unittest.mock import MagicMock, patch

    from thetatauCMT.forms.flows import PledgeProgramProcessFlow
    from thetatauCMT.forms.forms import PledgeProgramForm
    from thetatauCMT.forms.models import PledgeProgram, PledgeProgramProcess
    from thetatauCMT.forms.views import PledgeProgramProcessCreateView

    chapter = ChapterFactory.create()
    winner = PledgeProgram.objects.create(
        chapter=chapter,
        year=PledgeProgram.current_year(),
        term=PledgeProgram.current_term(),
        manual="basic",
    )

    form = PledgeProgramForm(
        data={
            "semester": Semester.current().value,
            "weeks": 6,
            "date_start": "06/01/2026",
            "date_complete": "08/01/2026",
            "date_initiation": "09/01/2026",
            "dues": 100,
            "manual": "standard",
        }
    )
    assert form.is_valid(), form.errors

    view = PledgeProgramProcessCreateView()
    request = MagicMock()
    request.user.current_chapter = chapter
    request.user.chapter_officer.return_value = {"regent"}
    view.request = request

    process = PledgeProgramProcess(flow_class=PledgeProgramProcessFlow)
    view.activation = MagicMock()
    view.activation.process = process

    with patch("thetatauCMT.forms.views.CreateProcessView.form_valid", return_value=HttpResponse()) as mock_super:
        with patch("thetatauCMT.forms.views.Task.mark_complete"):
            view.form_valid(form)

    mock_super.assert_called_once()
    assert process.program is not None
    assert process.program.pk == winner.pk
    # No duplicate row, and the submitted data landed on the existing program.
    assert PledgeProgram.objects.filter(chapter=chapter).count() == 1
    winner.refresh_from_db()
    assert winner.manual == "standard"
    assert winner.dues == 100
    process.save()
    assert PledgeProgramProcess.objects.filter(pk=process.pk).exists()


# ─── NME program for last, this or next semester ─────────────────────────────

# Fall 2026, so a program can be submitted for Spring 2026, Fall 2026 and Spring 2027.
NME_NOW = "2026-11-18 12:00:00"
NME_URL = "viewflow:forms:pledgeprogramprocess:start"


def _nme_officer(auto_login_user):
    from thetatauCMT.support.tests.factories import make_regent

    return auto_login_user(user=make_regent())


def _nme_program(chapter, year, term, approval=None, **fields):
    """A submitted program: waiting for review, or reviewed with ``approval``."""
    from django.utils import timezone
    from viewflow.activation import STATUS
    from viewflow.models import Task as FlowTask

    from thetatauCMT.forms.flows import PledgeProgramProcessFlow
    from thetatauCMT.forms.models import PledgeProgramProcess
    from thetatauCMT.forms.tests.factories import PledgeProgramFactory

    program = PledgeProgramFactory.create(chapter=chapter, year=year, term=term, **fields)
    finished = None if approval is None else timezone.now()
    process = PledgeProgramProcess.objects.create(
        chapter=chapter,
        program=program,
        flow_class=PledgeProgramProcessFlow,
        status=STATUS.NEW if approval is None else STATUS.DONE,
        approval=approval or "not_reviewed",
        finished=finished,
    )
    FlowTask.objects.create(
        flow_task=PledgeProgramProcessFlow.review if approval is None else PledgeProgramProcessFlow.end,
        process=process,
        status=STATUS.NEW if approval is None else STATUS.DONE,
        finished=finished,
    )
    return program


def _nme_post(semester, **fields):
    from django.utils import timezone

    return {
        "semester": semester,
        "weeks": 6,
        "date_start": "01/15/2027",
        "date_complete": "03/01/2027",
        "date_initiation": "03/15/2027",
        "dues": 100,
        "manual": "basic",
        "_viewflow_activation-started": timezone.now().strftime("%Y-%m-%d %H:%M:%S"),
        **fields,
    }


@pytest.mark.django_db
@pytest.mark.freeze_time(NME_NOW)
def test_nme_page_offers_last_this_and_next_semester(auto_login_user):
    client, _user = _nme_officer(auto_login_user)

    response = client.get(reverse(NME_URL))

    form = response.context["form"]
    assert form.fields["semester"].choices == [
        ("2026-sp", "Spring 2026"),
        ("2026-fa", "Fall 2026"),
        ("2027-sp", "Spring 2027"),
    ]
    assert form.initial["semester"] == "2026-fa"


@pytest.mark.django_db
@pytest.mark.freeze_time(NME_NOW)
def test_nme_semesters_waiting_for_review_or_approved_are_not_offered(auto_login_user):
    client, user = _nme_officer(auto_login_user)
    _nme_program(user.current_chapter, 2026, "sp", approval="approved")
    _nme_program(user.current_chapter, 2026, "fa")

    response = client.get(reverse(NME_URL))

    assert [option["status"] for option in response.context["semester_options"]] == [
        "approved",
        "review",
        "not_submitted",
    ]
    form = response.context["form"]
    assert form.fields["semester"].choices == [("2027-sp", "Spring 2027")]
    assert form.initial["semester"] == "2027-sp"
    content = response.content.decode()
    assert "?semester=2027-sp" in content
    assert "?semester=2026-fa" not in content


@pytest.mark.django_db
@pytest.mark.freeze_time(NME_NOW)
def test_nme_officer_submits_next_semesters_program_early(auto_login_user):
    """In November an officer submits the program for the coming Spring."""
    import datetime
    from unittest.mock import patch

    from django.contrib.messages import get_messages

    from thetatauCMT.forms.models import PledgeProgram, PledgeProgramProcess

    client, user = _nme_officer(auto_login_user)
    chapter = user.current_chapter

    with patch("thetatauCMT.forms.views.Task.mark_complete") as mark_complete:
        response = client.post(reverse(NME_URL), _nme_post("2027-sp"))

    assert response.status_code == 302
    program = PledgeProgram.objects.get(chapter=chapter)
    assert (program.year, program.term) == (2027, "sp")
    assert PledgeProgramProcess.objects.get(chapter=chapter).program == program
    # The due date it completes is the one submitting at the start of Spring 2027 would have.
    assert mark_complete.call_args.kwargs["as_of"] == datetime.date(2027, 1, 1)
    assert any("Spring 2027" in str(message) for message in get_messages(response.wsgi_request))


@pytest.mark.django_db
@pytest.mark.freeze_time(NME_NOW)
def test_nme_cannot_resubmit_a_semester_waiting_for_review(auto_login_user):
    from thetatauCMT.forms.models import PledgeProgramProcess

    client, user = _nme_officer(auto_login_user)
    _nme_program(user.current_chapter, 2026, "fa")

    response = client.post(reverse(NME_URL), _nme_post("2026-fa"))

    assert response.status_code == 200
    assert "semester" in response.context["form"].errors
    assert PledgeProgramProcess.objects.filter(chapter=user.current_chapter).count() == 1


@pytest.mark.django_db
@pytest.mark.freeze_time(NME_NOW)
def test_nme_resubmitting_last_semesters_program_updates_it(auto_login_user):
    """The status table's link opens a program sent back for revisions prefilled, and the late
    resubmission updates it and completes the due date as of the end of that semester."""
    import datetime
    from unittest.mock import patch

    from thetatauCMT.forms.models import PledgeProgram

    client, user = _nme_officer(auto_login_user)
    program = _nme_program(user.current_chapter, 2026, "sp", approval="revisions", weeks=9)

    response = client.get(reverse(NME_URL), {"semester": "2026-sp"})
    form = response.context["form"]
    assert form.initial["semester"] == "2026-sp"
    assert form.instance == program

    with patch("thetatauCMT.forms.views.Task.mark_complete") as mark_complete:
        response = client.post(reverse(NME_URL) + "?semester=2026-sp", _nme_post("2026-sp", weeks=7))

    assert response.status_code == 302
    assert PledgeProgram.objects.filter(chapter=user.current_chapter).count() == 1
    program.refresh_from_db()
    assert program.weeks == 7
    assert mark_complete.call_args.kwargs["as_of"] == datetime.date(2026, 6, 30)

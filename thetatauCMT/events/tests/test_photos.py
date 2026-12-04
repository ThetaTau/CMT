"""Event photos: adding, describing and deleting them, and the National Officers' review grid.

Acceptance criteria covered by name:
    * the event's chapter officers, National Officers and the event's creator manage its photos;
      anyone else is sent back to the event
    * several photos upload at once with one description, each in its own file, with a thumbnail
    * unreadable, oversized and too many photos are refused with a reason; the good ones still save
    * descriptions change and photos (and their files) are deleted from the photo manager
    * the event Edit page follows the same rule as the photos
    * a photo marked inappropriate is hidden from members, shown to the event's officers with the reason
    * the review grid is for National Officers only, shows thumbnails, and its query count does not
      grow with the number of photos
    * Best Photo and inappropriate marks toggle from the grid (JSON) or a plain post, and record the reviewer
    * "mark this page reviewed" moves the To review tab on
    * tabs count and filters narrow the grid
"""

import datetime
import io

import pytest
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from PIL import Image

from thetatauCMT.chapters.models import GREEK_ABR
from thetatauCMT.events.models import Picture
from thetatauCMT.events.tests.factories import EventFactory
from thetatauCMT.scores.models import ScoreType
from thetatauCMT.users.tests.factories import UserFactory

GREEK = list(GREEK_ABR.values())
EVENT_DATE = datetime.date(2026, 10, 20)
AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest", "HTTP_ACCEPT": "application/json"}


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


def _image_bytes(size=(1200, 800), color="navy", image_format="JPEG", orientation=None, mode="RGB"):
    image = Image.new(mode, size, color)
    output = io.BytesIO()
    options = {}
    if orientation:
        exif = Image.Exif()
        exif[0x0112] = orientation
        options["exif"] = exif.tobytes()
    image.save(output, format=image_format, **options)
    return output.getvalue()


def _upload(name="image.jpg", content=None, content_type="image/jpeg"):
    return SimpleUploadedFile(name, content if content is not None else _image_bytes(), content_type=content_type)


def _event(chapter, **kwargs):
    kwargs.setdefault("date", EVENT_DATE)
    return EventFactory.create(chapter=chapter, type=ScoreType.objects.filter(type="Evt").first(), **kwargs)


def _photo(event, name="image.jpg", description="Group photo, taken by Pat", **fields):
    return Picture.objects.create(event=event, image=_upload(name), description=description, **fields)


def _member(auto_login_user, chapter, name="Plain Member"):
    client, user = auto_login_user(user=UserFactory.create(chapter=chapter, name=name))
    return client, user


def _chapter_officer(auto_login_user, chapter, name="Chapter Officer"):
    client, user = _member(auto_login_user, chapter, name)
    officer, _ = Group.objects.get_or_create(name="officer")
    natoff, _ = Group.objects.get_or_create(name="natoff")
    user.groups.add(officer)
    user.groups.remove(natoff)
    user.current_roles = ["scribe"]
    user.save(update_fields=["current_roles"])
    client.force_login(user)
    return client, user


def _natoff(auto_login_user, name="National Officer"):
    client, user = auto_login_user(user=UserFactory.create(name=name))
    natoff, _ = Group.objects.get_or_create(name="natoff")
    user.groups.add(natoff)
    client.force_login(user)
    return client, user


def _messages(response):
    return [str(message) for message in response.context["messages"]]


# ===========================================================================
# Who manages an event's photos
# ===========================================================================


@pytest.mark.django_db
def test_officer_of_the_event_chapter_adds_several_photos_at_once(auto_login_user, chapter_factory, media_root):
    chapter = chapter_factory.create(name=GREEK[0])
    event = _event(chapter)
    client, officer = _chapter_officer(auto_login_user, chapter)

    response = client.post(
        event.get_photos_url(),
        {"form": "upload", "photos": [_upload(), _upload()], "description": "Bowling night, taken by Pat"},
    )

    assert response.status_code == 302
    assert response.url == event.get_photos_url()
    photos = list(event.pictures.order_by("pk"))
    assert [photo.description for photo in photos] == ["Bowling night, taken by Pat"] * 2
    assert {photo.uploaded_by_id for photo in photos} == {officer.pk}
    # Phones reuse names like image.jpg; each photo still keeps its own file.
    assert photos[0].image.name != photos[1].image.name
    assert all(photo.image.name.endswith("/image.jpg") for photo in photos)
    for photo in photos:
        assert photo.thumbnail.name
        with Image.open(media_root / photo.thumbnail.name) as thumbnail:
            assert max(thumbnail.size) == 480


@pytest.mark.django_db
def test_event_creator_who_is_not_an_officer_can_manage_its_photos(auto_login_user, chapter_factory):
    chapter = chapter_factory.create(name=GREEK[0])
    client, member = _member(auto_login_user, chapter)
    event = _event(chapter, created_by=member)

    response = client.get(event.get_photos_url())

    assert response.status_code == 200
    assert b"Add photos" in response.content


@pytest.mark.django_db
def test_member_who_did_not_create_the_event_cannot_change_its_photos(auto_login_user, chapter_factory):
    chapter = chapter_factory.create(name=GREEK[0])
    event = _event(chapter)
    photo = _photo(event)
    client, _member_user = _member(auto_login_user, chapter)

    response = client.get(event.get_photos_url(), follow=True)
    assert response.redirect_chain[-1][0] == event.get_absolute_url()
    assert any("can change its photos" in message for message in _messages(response))

    client.post(event.get_photos_url(), {"form": "upload", "photos": [_upload()], "description": "Sneaky"})
    client.post(
        event.get_photos_url(),
        {
            "form": "edit",
            "photos-TOTAL_FORMS": "1",
            "photos-INITIAL_FORMS": "1",
            "photos-0-id": photo.pk,
            "photos-0-description": photo.description,
            "photos-0-DELETE": "on",
        },
    )
    assert list(event.pictures.all()) == [photo]


@pytest.mark.django_db
def test_officer_of_another_chapter_cannot_change_its_photos(auto_login_user, chapter_factory):
    chapter = chapter_factory.create(name=GREEK[0])
    event = _event(chapter)
    client, _officer = _chapter_officer(auto_login_user, chapter_factory.create(name=GREEK[1]))

    response = client.get(event.get_photos_url())

    assert response.status_code == 302
    assert response.url == event.get_absolute_url()


@pytest.mark.django_db
def test_national_officer_manages_any_events_photos(auto_login_user, chapter_factory):
    event = _event(chapter_factory.create(name=GREEK[0]))
    client, _natoff_user = _natoff(auto_login_user)

    response = client.post(event.get_photos_url(), {"form": "upload", "photos": [_upload()], "description": "Ok"})

    assert response.status_code == 302
    assert event.pictures.count() == 1


@pytest.mark.django_db
def test_descriptions_change_and_deleted_photos_lose_their_files(
    auto_login_user, chapter_factory, media_root, django_capture_on_commit_callbacks
):
    chapter = chapter_factory.create(name=GREEK[0])
    event = _event(chapter)
    kept, deleted = _photo(event), _photo(event)
    deleted_files = [media_root / deleted.image.name, media_root / deleted.thumbnail.name]
    assert all(path.exists() for path in deleted_files)
    client, _officer = _chapter_officer(auto_login_user, chapter)

    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(
            event.get_photos_url(),
            {
                "form": "edit",
                "photos-TOTAL_FORMS": "2",
                "photos-INITIAL_FORMS": "2",
                "photos-0-id": kept.pk,
                "photos-0-description": "Group photo, taken by Sam",
                "photos-1-id": deleted.pk,
                "photos-1-description": deleted.description,
                "photos-1-DELETE": "on",
            },
            follow=True,
        )

    assert "Updated 1 description and deleted 1 photo on" in " ".join(_messages(response))
    assert [(photo.pk, photo.description) for photo in event.pictures.all()] == [(kept.pk, "Group photo, taken by Sam")]
    assert not any(path.exists() for path in deleted_files)
    assert (media_root / kept.image.name).exists()


@pytest.mark.django_db
def test_unreadable_photos_are_named_and_the_good_ones_still_save(auto_login_user, chapter_factory):
    chapter = chapter_factory.create(name=GREEK[0])
    event = _event(chapter)
    client, _officer = _chapter_officer(auto_login_user, chapter)
    heic = _upload("IMG_1234.HEIC", b"\x00\x00\x00\x18ftypheic", "image/heic")

    response = client.post(
        event.get_photos_url(),
        {"form": "upload", "photos": [_upload(), heic], "description": "Group photo"},
        follow=True,
    )

    assert event.pictures.count() == 1
    notices = " ".join(_messages(response))
    assert "Added 1 photo to" in notices
    assert "Not added: IMG_1234.HEIC (Use a JPEG, PNG, GIF or WebP photo." in notices


@pytest.mark.django_db
def test_upload_with_no_usable_photo_adds_nothing_and_says_why(auto_login_user, chapter_factory):
    chapter = chapter_factory.create(name=GREEK[0])
    event = _event(chapter)
    client, _officer = _chapter_officer(auto_login_user, chapter)
    tiff = _upload("scan.tiff", _image_bytes(image_format="TIFF"), "image/tiff")

    response = client.post(event.get_photos_url(), {"form": "upload", "photos": [tiff], "description": "Scan"})

    assert response.status_code == 200
    assert not event.pictures.exists()
    assert "No photos were added." in " ".join(_messages(response))
    assert "scan.tiff: Use a JPEG, PNG, GIF or WebP photo." in response.content.decode()


@pytest.mark.django_db
def test_upload_refuses_too_many_or_too_large_photos(auto_login_user, chapter_factory, monkeypatch):
    from thetatauCMT.events import forms

    chapter = chapter_factory.create(name=GREEK[0])
    event = _event(chapter)
    client, _officer = _chapter_officer(auto_login_user, chapter)
    monkeypatch.setattr(forms, "MAX_PHOTOS_PER_UPLOAD", 2)

    response = client.post(
        event.get_photos_url(),
        {"form": "upload", "photos": [_upload(), _upload(), _upload()], "description": "Too many"},
    )
    assert "Choose up to 2 photos at a time. You chose 3." in response.content.decode()

    monkeypatch.setattr(forms, "MAX_PHOTO_MB", 0)
    response = client.post(event.get_photos_url(), {"form": "upload", "photos": [_upload()], "description": "Big"})
    assert "image.jpg: This photo is" in response.content.decode()
    assert "The limit is 0 MB." in response.content.decode()
    assert not event.pictures.exists()


@pytest.mark.django_db
def test_photo_added_on_the_create_form_gets_a_thumbnail(auto_login_user, chapter_factory):
    chapter = chapter_factory.create(name=GREEK[0])
    client, _officer = _chapter_officer(auto_login_user, chapter)
    data = {
        "name": "Past Bowling Night",
        "date": "2026-10-20",
        "type": ScoreType.objects.filter(type="Evt").first().pk,
        "description": "Bowling",
        "duration": 1,
        "miles": 0,
        "form-TOTAL_FORMS": "1",
        "form-INITIAL_FORMS": "0",
        "form-MIN_NUM_FORMS": "0",
        "form-MAX_NUM_FORMS": "1000",
        "form-0-description": "Group photo, taken by Pat",
        "form-0-image": _upload(),
    }

    assert client.post(reverse("events:add"), data).status_code == 302

    photo = Picture.objects.get(event__name="Past Bowling Night")
    assert photo.thumbnail.name


# ===========================================================================
# The event Edit page follows the same rule
# ===========================================================================


@pytest.mark.django_db
def test_member_who_did_not_create_the_event_cannot_edit_it(auto_login_user, chapter_factory):
    chapter = chapter_factory.create(name=GREEK[0])
    event = _event(chapter, name="Officers Only")
    client, _member_user = _member(auto_login_user, chapter)

    response = client.get(event.get_update_url())
    assert response.status_code == 302
    assert response.url == event.get_absolute_url()

    client.post(event.get_update_url(), {"name": "Renamed by a member"})
    event.refresh_from_db()
    assert event.name == "Officers Only"
    assert b'href="%s"' % event.get_update_url().encode() not in client.get(event.get_absolute_url()).content


@pytest.mark.django_db
def test_event_creator_can_edit_their_event(auto_login_user, chapter_factory):
    chapter = chapter_factory.create(name=GREEK[0])
    client, member = _member(auto_login_user, chapter)
    event = _event(chapter, created_by=member)

    assert client.get(event.get_update_url()).status_code == 200
    detail = client.get(event.get_absolute_url())
    assert detail.context["can_edit"] is True
    assert event.get_photos_url() in detail.content.decode()


# ===========================================================================
# What members see
# ===========================================================================


@pytest.mark.django_db
def test_inappropriate_photo_is_hidden_from_members_and_shown_to_officers_with_the_reason(
    auto_login_user, chapter_factory
):
    chapter = chapter_factory.create(name=GREEK[0])
    event = _event(chapter)
    shown = _photo(event)
    hidden = _photo(event, inappropriate=True, inappropriate_reason="Shows an open container")

    client, _member_user = _member(auto_login_user, chapter)
    response = client.get(event.get_absolute_url())
    assert list(response.context["photos"]) == [shown]
    assert "Shows an open container" not in response.content.decode()

    client, _officer = _chapter_officer(auto_login_user, chapter, name="Scribe Person")
    response = client.get(event.get_absolute_url())
    assert list(response.context["photos"]) == [shown, hidden]
    content = response.content.decode()
    assert "A National Officer marked this photo inappropriate: Shows an open container" in content
    assert shown.thumbnail.url in content
    assert shown.image.url in content


# ===========================================================================
# The National Officers' review grid
# ===========================================================================


@pytest.mark.django_db
def test_photo_review_is_for_national_officers_only(auto_login_user, chapter_factory):
    chapter = chapter_factory.create(name=GREEK[0])
    photo = _photo(_event(chapter))

    client, _officer = _chapter_officer(auto_login_user, chapter)
    assert client.get(reverse("events:photo_review")).url == reverse("home")
    response = client.post(reverse("events:photo_review_action", args=[photo.pk]), {"action": "best"})
    assert response.url == reverse("home")
    photo.refresh_from_db()
    assert photo.best_photo is False

    client, _natoff_user = _natoff(auto_login_user)
    assert client.get(reverse("events:photo_review")).status_code == 200


@pytest.mark.django_db
def test_review_grid_shows_lazy_thumbnails_with_a_bounded_number_of_queries(auto_login_user, chapter_factory):
    chapter = chapter_factory.create(name=GREEK[0])
    event = _event(chapter)
    photo = _photo(event)
    client, _natoff_user = _natoff(auto_login_user)
    url = reverse("events:photo_review")

    response = client.get(url)
    content = response.content.decode()
    assert f'<img src="{photo.thumbnail.url}"' in content
    assert 'loading="lazy"' in content
    assert response.context["photo_data"][0]["full"] == photo.image.url

    with CaptureQueriesContext(connection) as few:
        client.get(url)
    for index in range(8):
        _photo(_event(chapter, name=f"Event {index}"), uploaded_by=UserFactory.create())
    with CaptureQueriesContext(connection) as many:
        assert len(client.get(url).context["photos"]) == 9
    assert len(many) == len(few)


@pytest.mark.django_db
def test_review_tabs_count_and_list_the_right_photos(auto_login_user, chapter_factory):
    event = _event(chapter_factory.create(name=GREEK[0]))
    reviewer = UserFactory.create(name="Earlier Reviewer")
    waiting = _photo(event)
    best = _photo(event, best_photo=True, reviewed_by=reviewer, reviewed_at=datetime.datetime.now(datetime.UTC))
    hidden = _photo(event, inappropriate=True, reviewed_by=reviewer, reviewed_at=datetime.datetime.now(datetime.UTC))
    client, _natoff_user = _natoff(auto_login_user)
    url = reverse("events:photo_review")

    response = client.get(url)
    assert {tab["key"]: tab["count"] for tab in response.context["tabs"]} == {
        "review": 1,
        "best": 1,
        "hidden": 1,
        "all": 3,
    }
    assert response.context["photos"] == [waiting]
    assert client.get(url, {"show": "best"}).context["photos"] == [best]
    assert client.get(url, {"show": "hidden"}).context["photos"] == [hidden]
    assert client.get(url, {"show": "all"}).context["photos"] == [hidden, best, waiting]


@pytest.mark.django_db
def test_review_filters_narrow_the_grid(auto_login_user, chapter_factory, region_factory):
    region = region_factory.create(name="Photo Test Region")
    chapter = chapter_factory.create(name=GREEK[0], region=region)
    other = chapter_factory.create(name=GREEK[1])
    assert other.region_id != region.pk
    bowling = _photo(_event(chapter, name="Bowling Night"), description="Lane 4, taken by Pat")
    hike = _photo(_event(other, name="Spring Hike", date=datetime.date(2026, 4, 1)))
    convention = _photo(_event(None, name="Convention", is_national=True))
    client, _natoff_user = _natoff(auto_login_user)
    url = reverse("events:photo_review")

    def listed(**params):
        return client.get(url, {"show": "all", **params}).context["photos"]

    assert listed() == [convention, hike, bowling]
    assert listed(chapter=chapter.slug) == [bowling]
    assert listed(region=region.slug) == [bowling]
    assert listed(region="national") == [convention]
    assert listed(date_from="2026-10-01") == [convention, bowling]
    assert listed(date_to="2026-05-01") == [hike]
    assert listed(q="hike") == [hike]
    assert listed(q="lane 4") == [bowling]
    response = client.get(url, {"show": "all", "event": hike.event_id})
    assert response.context["photos"] == [hike]
    assert response.context["filtered_event"] == hike.event


@pytest.mark.django_db
def test_best_photo_mark_answers_the_script_with_the_new_state(auto_login_user, chapter_factory):
    photo = _photo(_event(chapter_factory.create(name=GREEK[0])), inappropriate=True, inappropriate_reason="Blurry")
    client, natoff = _natoff(auto_login_user, name="Grand Scribe")
    url = reverse("events:photo_review_action", args=[photo.pk])

    state = client.post(url, {"action": "best"}, **AJAX).json()

    assert state["best"] is True
    assert state["hidden"] is False
    assert state["reason"] == ""
    assert state["reviewed"].startswith("Reviewed by Grand Scribe on ")
    photo.refresh_from_db()
    assert (photo.best_photo, photo.inappropriate, photo.reviewed_by_id) == (True, False, natoff.pk)
    assert photo.reviewed_at is not None

    assert client.post(url, {"action": "not_best"}, **AJAX).json()["best"] is False


@pytest.mark.django_db
def test_inappropriate_mark_keeps_the_reason_and_can_be_undone(auto_login_user, chapter_factory):
    photo = _photo(_event(chapter_factory.create(name=GREEK[0])), best_photo=True)
    client, _natoff_user = _natoff(auto_login_user)
    url = reverse("events:photo_review_action", args=[photo.pk])
    review_url = reverse("events:photo_review") + "?show=all"

    response = client.post(url, {"action": "hide", "reason": "  Shows an open container  ", "next": review_url})

    assert response.url == review_url
    photo.refresh_from_db()
    assert (photo.inappropriate, photo.inappropriate_reason, photo.best_photo) == (
        True,
        "Shows an open container",
        False,
    )
    client.post(url, {"action": "unhide"})
    photo.refresh_from_db()
    assert (photo.inappropriate, photo.inappropriate_reason) == (False, "")


@pytest.mark.django_db
def test_unknown_review_action_is_refused(auto_login_user, chapter_factory):
    photo = _photo(_event(chapter_factory.create(name=GREEK[0])))
    client, _natoff_user = _natoff(auto_login_user)

    response = client.post(reverse("events:photo_review_action", args=[photo.pk]), {"action": "delete"}, **AJAX)

    assert response.status_code == 400
    assert Picture.objects.filter(pk=photo.pk, reviewed_at__isnull=True).exists()


@pytest.mark.django_db
def test_marking_a_page_reviewed_only_touches_the_unreviewed_photos_listed(auto_login_user, chapter_factory):
    event = _event(chapter_factory.create(name=GREEK[0]))
    earlier = UserFactory.create(name="Earlier Reviewer")
    listed = _photo(event)
    already = _photo(event, reviewed_by=earlier, reviewed_at=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC))
    not_listed = _photo(event)
    client, natoff = _natoff(auto_login_user)
    review_url = reverse("events:photo_review")

    response = client.post(
        reverse("events:photo_review_mark"),
        {"photo": [listed.pk, already.pk], "next": review_url},
        follow=True,
    )

    assert "Marked 1 photo as reviewed." in _messages(response)
    assert response.context["photos"] == [not_listed]
    listed.refresh_from_db()
    already.refresh_from_db()
    assert listed.reviewed_by_id == natoff.pk
    assert already.reviewed_by_id == earlier.pk


# ===========================================================================
# Thumbnails, files and the National Officers' events table
# ===========================================================================


@pytest.mark.django_db
def test_thumbnail_is_turned_the_way_the_camera_was_held(chapter_factory, media_root):
    event = _event(chapter_factory.create(name=GREEK[0]))
    # EXIF orientation 6: the camera was turned a quarter, so the photo shows taller than wide.
    photo = Picture.objects.create(
        event=event, image=_upload(content=_image_bytes(size=(1200, 800), orientation=6)), description="Portrait"
    )

    with Image.open(media_root / photo.thumbnail.name) as thumbnail:
        assert thumbnail.size == (320, 480)
        assert thumbnail.format == "JPEG"


@pytest.mark.django_db
def test_transparent_png_gets_a_jpeg_thumbnail(chapter_factory, media_root):
    event = _event(chapter_factory.create(name=GREEK[0]))
    png = _upload("logo.png", _image_bytes(size=(600, 600), color=(0, 0, 0, 0), image_format="PNG", mode="RGBA"))

    photo = Picture.objects.create(event=event, image=png, description="Logo")

    with Image.open(media_root / photo.thumbnail.name) as thumbnail:
        assert (thumbnail.format, thumbnail.mode) == ("JPEG", "RGB")
        assert thumbnail.getpixel((10, 10)) == (255, 255, 255)


@pytest.mark.django_db
def test_deleting_a_photo_keeps_a_file_another_photo_still_uses(
    chapter_factory, media_root, django_capture_on_commit_callbacks
):
    event = _event(chapter_factory.create(name=GREEK[0]))
    first, second = _photo(event), _photo(event)
    # Before each photo had its own folder, two photos could end up sharing one file.
    Picture.objects.filter(pk=second.pk).update(image=first.image.name)
    second.refresh_from_db()
    shared = media_root / first.image.name

    with django_capture_on_commit_callbacks(execute=True):
        first.delete()
    assert shared.exists()

    with django_capture_on_commit_callbacks(execute=True):
        second.delete()
    assert not shared.exists()


@pytest.mark.django_db
def test_thumbnail_command_fills_in_missing_thumbnails(chapter_factory, media_root):
    event = _event(chapter_factory.create(name=GREEK[0]))
    old, lost = _photo(event), _photo(event)
    Picture.objects.filter(pk__in=[old.pk, lost.pk]).update(thumbnail="")
    (media_root / lost.image.name).unlink()
    output = io.StringIO()

    call_command("make_event_photo_thumbnails", stdout=output)

    old.refresh_from_db()
    lost.refresh_from_db()
    assert old.thumbnail.name and (media_root / old.thumbnail.name).exists()
    assert lost.thumbnail.name == ""
    assert f"Could not read photo {lost.pk}" in output.getvalue()
    assert "Made 1 thumbnail. 1 could not be read." in output.getvalue()


@pytest.mark.django_db
def test_all_events_table_shows_thumbnails_linked_to_the_review_grid(auto_login_user, chapter_factory):
    event = _event(chapter_factory.create(name=GREEK[0]), name="Table Thumbnails")
    photo = _photo(event, description='"><script>alert(1)</script>')
    client, _natoff_user = _natoff(auto_login_user)

    content = client.get(reverse("events:list_all"), {"name": "Table Thumbnails"}).content.decode()

    assert f'<img src="{photo.thumbnail.url}"' in content
    assert f"{reverse('events:photo_review')}?event={event.pk}&amp;show=all" in content
    assert photo.image.url not in content
    assert "<script>alert(1)</script>" not in content

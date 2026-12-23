from allauth.account.views import LogoutView
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth.views import (
    PasswordResetCompleteView,
    PasswordResetConfirmView,
    PasswordResetDoneView,
    PasswordResetView,
)
from django.shortcuts import redirect
from django.urls import include, path, re_path
from django.views import defaults as default_views
from django.views.generic import RedirectView, TemplateView
from material.frontend.urls import modules
from oauth2_provider import urls as oauth2_urls

from core.address import ZipCodeAutocomplete
from core.material_admin import admin_url_regex
from core.views import HomeView
from thetatauCMT.guides.views import HelpHubView
from thetatauCMT.users.views import ConfirmEmailView, UserLookupLoginView


def home_redirect(request):
    return redirect("http://127.0.0.1")


urlpatterns = [
    path("django_plotly_dash/", include("django_plotly_dash.urls")),
    # Login and OIDC endpoints only; applications are managed in Django admin.
    path(
        "o/",
        include((oauth2_urls.base_urlpatterns + oauth2_urls.oidc_urlpatterns, oauth2_urls.app_name)),
    ),
    # Mailjet delivery/engagement tracking webhook (django-anymail). Secured via
    # ANYMAIL["WEBHOOK_SECRET"]. Feeds thetatauCMT.email_tracking signal receivers.
    path("anymail/", include("anymail.urls")),
    path(
        "zipcode-autocomplete/",
        ZipCodeAutocomplete.as_view(),
        name="zipcode-autocomplete",
    ),
    path("", HomeView.as_view(template_name="pages/home.html"), name="home"),
    path("", include("allauth_2fa.urls")),
    path(
        "favicon.ico",
        RedirectView.as_view(url=settings.STATIC_URL + "images/favicon.png", permanent=True),
    ),
    # wp-content/* must remain re_path due to wildcard
    re_path(r"^wp-content/*", home_redirect),
    path(
        "about/",
        TemplateView.as_view(template_name="pages/about.html"),
        name="about",
    ),
    path("help/", HelpHubView.as_view(), name="help"),
    path(
        "electronic_terms/",
        TemplateView.as_view(template_name="pages/electronic_terms.html"),
        name="electronic_terms",
    ),
    path(
        "reset/<uidb64>/<token>/",
        PasswordResetConfirmView.as_view(
            template_name="account/password_reset_confirm.html",
        ),
        name="password_reset_confirm",
    ),
    path(
        "reset/done/",
        PasswordResetCompleteView.as_view(template_name="account/password_reset_complete.html"),
        name="password_reset_complete",
    ),
    path(
        "password_reset/",
        PasswordResetView.as_view(template_name="account/password_reset.html"),
        name="password_reset",
    ),
    path(
        "password_reset/done/",
        PasswordResetDoneView.as_view(template_name="account/password_reset_done.html"),
        name="password_reset_done",
    ),
    # Django Admin, use {% url 'admin:index' %}
    # admin_url_regex() anchors settings.ADMIN_URL so re.search cannot also match
    # the admin under an arbitrary prefix.
    re_path(admin_url_regex(), admin.site.urls),
    # User management
    path("users/", include("thetatauCMT.users.urls", namespace="users")),
    path("accounts/login/", UserLookupLoginView.as_view(), name="login"),
    path("accounts/logout/", LogoutView.as_view(), name="logout"),
    path(
        "accounts/confirm-email/<key>/",
        ConfirmEmailView.as_view(),
        name="account_confirm_email",
    ),
    path("accounts/", include("allauth.urls")),
    # Your stuff: custom urls includes go here
    path("", RedirectView.as_view(url="/workflow/", permanent=False)),
    path(
        "report_builder/",
        include("thetatauCMT.configs.urls"),
        name="report_builder",
    ),
    path("", include((modules.urls))),
    path("ckeditor/", include("django_ckeditor_5.urls")),
    path("email-signals/", include("email_signals.urls")),
    path("terms/", include("termsandconditions.urls")),
    path(
        "privacy/",
        RedirectView.as_view(url="/terms/view/privacy/", permanent=True),
        name="privacy",
    ),
    path(
        "eula/",
        RedirectView.as_view(url="/terms/view/eula/", permanent=True),
        name="eula",
    ),
    path("regions/", include("thetatauCMT.regions.urls", namespace="regions")),
    path("chapters/", include("thetatauCMT.chapters.urls", namespace="chapters")),
    path("events/", include("thetatauCMT.events.urls", namespace="events")),
    path("attendance/", include("thetatauCMT.attendance.urls", namespace="attendance")),
    path("jobs/", include("thetatauCMT.jobs.urls", namespace="jobs")),
    path("nominations/", include("thetatauCMT.nominations.urls", namespace="nominations")),
    path("notes/", include("thetatauCMT.notes.urls", namespace="notes")),
    path("goals/", include("thetatauCMT.objectives.urls", namespace="objectives")),
    path("trainings/", include("thetatauCMT.trainings.urls", namespace="trainings")),
    path("finances/", include("thetatauCMT.finances.urls", namespace="finances")),
    path("scores/", include("thetatauCMT.scores.urls", namespace="scores")),
    path("submissions/", include("thetatauCMT.submissions.urls", namespace="submissions")),
    path("surveys/", include("thetatauCMT.surveys.urls", namespace="surveys")),
    path("forms/", include("thetatauCMT.forms.urls", namespace="forms")),
    path("transitions/", include("thetatauCMT.transitions.urls", namespace="transitions")),
    path("biglittle/", include("thetatauCMT.biglittle.urls", namespace="biglittle")),
    path("support/", include("thetatauCMT.support.urls", namespace="support")),
    path("competitions/", include("thetatauCMT.competitions.urls", namespace="competitions")),
    path(
        "pledgepins/",
        RedirectView.as_view(url="/forms/pledge-pins/", permanent=True),
        name="pledgepins",
    ),
    path(
        "pledgepin/",
        RedirectView.as_view(url="/forms/pledge-pins/", permanent=True),
        name="pledgepin",
    ),
    path("tasks/", include("thetatauCMT.tasks.urls", namespace="tasks")),
    path("ballots/", include("thetatauCMT.ballots.urls", namespace="ballots")),
    path("contact-sync/", include("thetatauCMT.contact_sync.urls", namespace="contact_sync")),
    path("awards/", include("thetatauCMT.awards.urls", namespace="awards")),
    path("features/", include("thetatauCMT.guides.urls", namespace="guides")),
    path(
        "email-tracking/",
        include("thetatauCMT.email_tracking.urls", namespace="email_tracking"),
    ),
    path(
        "rmp/",
        RedirectView.as_view(pattern_name="forms:rmp", permanent=True),
        name="rmp",
    ),
    path(
        "initiation/",
        RedirectView.as_view(pattern_name="forms:initiation", permanent=True),
    ),
    path(
        "officer/",
        RedirectView.as_view(pattern_name="forms:officer", permanent=True),
    ),
    path("status/", RedirectView.as_view(pattern_name="forms:status", permanent=True)),
    path(
        "pledgeform/",
        RedirectView.as_view(pattern_name="forms:pledgeform", permanent=True),
    ),
    path(
        "pledgeform-alt/",
        RedirectView.as_view(pattern_name="forms:pledgeform-alt", permanent=True),
    ),
    path(
        "report/",
        RedirectView.as_view(pattern_name="viewflow:forms:hseducation:start", permanent=False),
        name="report_redirect",
    ),
    path(
        "education/",
        RedirectView.as_view(pattern_name="viewflow:forms:hseducation:start", permanent=True),
    ),
    path(
        "nme-program/",
        RedirectView.as_view(pattern_name="viewflow:forms:pledgeprogramprocess:start", permanent=True),
    ),
    path(
        "conventionform/",
        RedirectView.as_view(pattern_name="viewflow:forms:convention:start", permanent=True),
        name="conventionform",
    ),
    path(
        "osmform/",
        RedirectView.as_view(pattern_name="viewflow:forms:osm:start", permanent=True),
        name="osmform",
    ),
    path(
        "alumniexclusionform/",
        RedirectView.as_view(pattern_name="viewflow:forms:alumniexclusion:start", permanent=True),
        name="alumniexclusion",
    ),
    path(
        "gear/",
        RedirectView.as_view(pattern_name="submissions:gear", permanent=True),
        name="gear",
    ),
    path(
        "update/",
        RedirectView.as_view(pattern_name="users:lookup_search", permanent=True),
        name="update_lookup",
    ),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

if settings.DEBUG:
    from allauth.core.ratelimit import respond_429

    # This allows the error pages to be debugged during development, just visit
    # these url in browser to see how these error pages look like.
    urlpatterns += [
        path(
            "400/",
            default_views.bad_request,
            kwargs={"exception": Exception("Bad Request!")},
        ),
        path(
            "403/",
            default_views.permission_denied,
            kwargs={"exception": Exception("Permission Denied")},
        ),
        path(
            "404/",
            default_views.page_not_found,
            kwargs={"exception": Exception("Page not Found")},
        ),
        # allauth's answer when a sign-in, sign-up or password-reset rate limit trips.
        path("429/", respond_429),
        path("500/", default_views.server_error),
    ]
    if "debug_toolbar" in settings.INSTALLED_APPS:
        import debug_toolbar

        urlpatterns = [
            path("__debug__/", include(debug_toolbar.urls)),
        ] + urlpatterns

if settings.DEBUG or "staging" in (settings.SETTINGS_MODULE or ""):
    urlpatterns += [
        path("herald/", include("herald.urls")),
    ]

if "silk" in settings.INSTALLED_APPS:
    urlpatterns += [
        path("silk/", include("silk.urls", namespace="silk")),
    ]

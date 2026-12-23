"""CMT is an OAuth2/OIDC provider for Open edX: it shares identity, never a CMT login."""

import base64
import datetime
import hashlib
from urllib.parse import parse_qs, urlparse

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from oauth2_provider.models import AccessToken, Application

pytestmark = pytest.mark.django_db

REDIRECT_URI = "https://client.example/auth/complete/cmt/"
CLIENT_SECRET = "test-client-secret"


@pytest.fixture
def application():
    return Application.objects.create(
        name="Open edX",
        client_type=Application.CLIENT_CONFIDENTIAL,
        authorization_grant_type=Application.GRANT_AUTHORIZATION_CODE,
        redirect_uris=REDIRECT_URI,
        client_secret=CLIENT_SECRET,
        algorithm=Application.HS256_ALGORITHM,
        hash_client_secret=False,
    )


def _bearer(user, application):
    token = AccessToken.objects.create(
        user=user,
        application=application,
        token=f"token-{user.pk}",
        scope="openid",
        expires=timezone.now() + datetime.timedelta(hours=1),
    )
    return {"HTTP_AUTHORIZATION": f"Bearer {token.token}"}


@pytest.mark.parametrize(
    "path",
    ["/o/applications/", "/o/applications/register/", "/o/authorized_tokens/"],
)
def test_management_pages_are_not_exposed(auto_login_user, path):
    client, _ = auto_login_user()
    assert client.get(path).status_code == 404


def test_member_cannot_register_an_application(auto_login_user):
    client, _ = auto_login_user()
    client.post(
        "/o/applications/register/",
        {
            "name": "Not allowed",
            "client_id": "not-allowed",
            "client_secret": CLIENT_SECRET,
            "client_type": Application.CLIENT_CONFIDENTIAL,
            "authorization_grant_type": Application.GRANT_AUTHORIZATION_CODE,
            "redirect_uris": REDIRECT_URI,
            "algorithm": Application.HS256_ALGORITHM,
        },
    )
    assert not Application.objects.exists()


@pytest.mark.parametrize("superuser", [False, True])
def test_access_token_is_not_a_cmt_login(auto_login_user, application, superuser):
    _, user = auto_login_user()
    get_user_model().objects.filter(pk=user.pk).update(is_staff=superuser, is_superuser=superuser)
    headers = _bearer(user, application)
    for url in (reverse("trainings:list"), reverse("admin:index")):
        response = Client().get(url, **headers)
        assert response.status_code == 302
        assert "login" in response["Location"]
        assert response.wsgi_request.user.is_anonymous


def test_authorization_code_login_still_returns_identity(auto_login_user, application):
    """The flow Open edX uses: authorize, exchange the code, then read userinfo."""
    client, user = auto_login_user()
    verifier = "v" * 48
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    params = {
        "client_id": application.client_id,
        "response_type": "code",
        "scope": "openid",
        "redirect_uri": REDIRECT_URI,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    assert client.get(reverse("oauth2_provider:authorize"), params).status_code == 200
    response = client.post(reverse("oauth2_provider:authorize"), {**params, "allow": "Authorize"})
    assert response.status_code == 302 and response["Location"].startswith(REDIRECT_URI)
    code = parse_qs(urlparse(response["Location"]).query)["code"][0]

    token = Client().post(
        reverse("oauth2_provider:token"),
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "client_id": application.client_id,
            "client_secret": CLIENT_SECRET,
            "code_verifier": verifier,
        },
    )
    assert token.status_code == 200

    # Same path as OpenEdX/auth.py, which has no trailing slash.
    userinfo = Client().get("/o/userinfo", follow=True, HTTP_AUTHORIZATION=f"Bearer {token.json()['access_token']}")
    assert userinfo.status_code == 200
    assert userinfo.json()["sub"] == str(user.pk)
    assert userinfo.json()["email"] == user.email
    assert userinfo.json()["name"] == user.name

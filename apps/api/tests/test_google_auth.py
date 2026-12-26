"""Google sign-in: the redirect, the callback's checks, and finding, linking or creating accounts."""

from __future__ import annotations

import base64
import hashlib
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from cortexbi_api import google
from cortexbi_api.models import Membership, User
from cortexbi_api.services import Services
from cortexbi_api.settings import Settings

pytestmark = pytest.mark.integration

CLIENT_ID = "test-client.apps.googleusercontent.com"
SECRET = "GOCSPX-test-secret"  # noqa: S105 - a test value


@pytest.fixture
def google_on(settings: Settings) -> Settings:
    settings.google_client_id = CLIENT_ID
    settings.google_client_secret = SecretStr(SECRET)
    return settings


class FakeGoogle:
    """Google's token endpoint: checks the request, answers with an ID token built from ``claims``."""

    def __init__(self) -> None:
        self.claims: dict[str, Any] = {}
        self.requests: list[dict[str, list[str]]] = []
        self.status = 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert str(request.url) == google.TOKEN_URL
        form = parse_qs(request.content.decode())
        self.requests.append(form)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "invalid_grant"})
        token = jwt.encode(self.claims, "any-key-google-signs-with-its-own", algorithm="HS256")
        return httpx.Response(200, json={"id_token": token, "access_token": "unused"})


async def _start(client: httpx.AsyncClient, **params: str) -> dict[str, str]:
    """Begin the flow; returns the query Google would receive."""
    response = await client.get("/api/v1/auth/google/start", params=params)
    assert response.status_code == 302
    location = urlsplit(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == google.AUTHORIZE_URL
    return {k: v[0] for k, v in parse_qs(location.query).items()}


def _claims(query: dict[str, str], **changes: Any) -> dict[str, Any]:
    base = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "sub": "google-sub-123",
        "email": "gail@example.com",
        "email_verified": True,
        "name": "Gail Google",
        "nonce": query["nonce"],
        "iat": int(time.time()),
        "exp": int(time.time()) + 3600,
    }
    return {**base, **changes}


async def _callback(client: httpx.AsyncClient, query: dict[str, str], **params: str) -> httpx.Response:
    return await client.get(
        "/api/v1/auth/google/callback", params={"code": "auth-code", "state": query["state"], **params}
    )


@pytest.fixture
def fake_google(services: Services) -> FakeGoogle:
    fake = FakeGoogle()
    services.http_transport = httpx.MockTransport(fake)
    return fake


async def test_providers_says_whether_google_is_on(client: httpx.AsyncClient, settings: Settings) -> None:
    assert (await client.get("/api/v1/auth/providers")).json() == {"google": False}
    assert (await client.get("/api/v1/auth/google/start")).status_code == 404
    settings.google_client_id = CLIENT_ID
    settings.google_client_secret = SecretStr(SECRET)
    assert (await client.get("/api/v1/auth/providers")).json() == {"google": True}


async def test_new_google_account_signs_in_with_its_own_workspace(
    google_on: Settings, client: httpx.AsyncClient, fake_google: FakeGoogle, services: Services
) -> None:
    query = await _start(client, next="/w/somewhere")
    assert query["client_id"] == CLIENT_ID
    assert query["redirect_uri"] == "http://localhost:3000/api/v1/auth/google/callback"
    assert query["scope"] == "openid email profile"
    assert query["code_challenge_method"] == "S256"
    assert client.cookies.get(google.FLOW_COOKIE)

    fake_google.claims = _claims(query)
    response = await _callback(client, query)
    assert response.status_code == 302
    assert response.headers["location"] == "http://localhost:3000/w/somewhere"
    # Google got the code, our secret, and the PKCE verifier matching the challenge we sent.
    form = fake_google.requests[0]
    assert form["code"] == ["auth-code"]
    assert form["client_secret"] == [SECRET]
    verifier = form["code_verifier"][0]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert challenge == query["code_challenge"]

    # Signed in: the session cookies work, the flow cookie is gone.
    me = (await client.get("/api/v1/auth/me")).json()
    assert me["email"] == "gail@example.com"
    assert me["name"] == "Gail Google"
    assert client.cookies.get(google.FLOW_COOKIE) is None
    workspaces = (await client.get("/api/v1/workspaces")).json()
    assert [w["name"] for w in workspaces] == ["Gail Google's workspace"]

    # No password can open a Google-only account.
    login = await client.post("/api/v1/auth/login", json={"email": "gail@example.com", "password": "!google"})
    assert login.status_code == 401

    # Signing in again finds the same account by its Google id, even if the email changed.
    client.cookies.clear()
    again = await _start(client)
    fake_google.claims = _claims(again, email="gail.new@example.com")
    assert (await _callback(client, again)).headers["location"] == "http://localhost:3000/w"
    async with services.sessions() as session:
        users = (await session.scalars(select(User))).all()
    assert len(users) == 1


async def test_google_links_to_an_existing_account_with_the_same_email(
    google_on: Settings, client: httpx.AsyncClient, fake_google: FakeGoogle, register: Any, services: Services
) -> None:
    await register(client, "Linda@Example.com", "Linda")
    client.cookies.clear()
    query = await _start(client)
    fake_google.claims = _claims(query, email="linda@example.com", sub="linda-sub")
    assert (await _callback(client, query)).status_code == 302
    assert (await client.get("/api/v1/auth/me")).json()["name"] == "Linda"
    async with services.sessions() as session:
        user = await session.scalar(select(User))
        assert user is not None
        assert user.google_sub == "linda-sub"
    # The password still works too.
    login = await client.post(
        "/api/v1/auth/login", json={"email": "Linda@Example.com", "password": "correct-horse-battery"}
    )
    assert login.status_code == 200


async def test_an_invitation_joins_the_inviting_workspace(
    google_on: Settings,
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    fake_google: FakeGoogle,
    register: Any,
    first_workspace: Any,
    services: Services,
) -> None:
    await register(client, "inviter-g@example.com")
    ws = await first_workspace(client)
    invited = await client.post(
        f"/api/v1/workspaces/{ws}/invitations", json={"email": "gail@example.com", "role": "editor"}
    )
    token = invited.json()["link"].rsplit("/", 1)[1]

    guest = make_client()
    query = await _start(guest, invite=token, next=f"/invite/{token}")
    fake_google.claims = _claims(query)
    response = await _callback(guest, query)
    assert response.headers["location"] == f"http://localhost:3000/w/{ws}", "the used link is gone"
    workspaces = (await guest.get("/api/v1/workspaces")).json()
    assert [(w["id"], w["role"]) for w in workspaces] == [(ws, "editor")]
    async with services.sessions() as session:
        count = len((await session.scalars(select(Membership))).all())
    assert count == 2, "no extra workspace for the invited person"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"aud": "someone-else.apps.googleusercontent.com"}, "google_failed"),
        ({"iss": "https://evil.example"}, "google_failed"),
        ({"nonce": "replayed"}, "google_failed"),
        ({"exp": int(time.time()) - 3600}, "google_failed"),
        ({"email_verified": False}, "google_unverified"),
    ],
)
async def test_bad_id_tokens_are_refused(
    google_on: Settings,
    client: httpx.AsyncClient,
    fake_google: FakeGoogle,
    services: Services,
    change: dict[str, Any],
    code: str,
) -> None:
    query = await _start(client)
    fake_google.claims = _claims(query, **change)
    response = await _callback(client, query)
    assert response.headers["location"] == f"http://localhost:3000/login?error={code}"
    assert (await client.get("/api/v1/auth/me")).status_code == 401
    async with services.sessions() as session:
        assert (await session.scalars(select(User))).all() == []


async def test_the_flow_must_be_this_browsers_own(
    google_on: Settings,
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    fake_google: FakeGoogle,
) -> None:
    query = await _start(client)
    fake_google.claims = _claims(query)
    to_login = "http://localhost:3000/login?error="

    # Wrong state (a forged or replayed callback).
    assert (await _callback(client, {**query, "state": "forged"})).headers[
        "location"
    ] == to_login + "google_expired"
    # Another browser, without the flow cookie.
    other = make_client()
    assert (await _callback(other, query)).headers["location"] == to_login + "google_expired"
    # The person pressed "Cancel" at Google.
    fresh = await _start(client)
    cancelled = await client.get(
        "/api/v1/auth/google/callback", params={"state": fresh["state"], "error": "access_denied"}
    )
    assert cancelled.headers["location"] == to_login + "google_cancelled"
    # Google refused the code.
    fresh = await _start(client)
    fake_google.status = 400
    assert (await _callback(client, fresh)).headers["location"] == to_login + "google_failed"
    assert fake_google.requests, "the code was sent only when the state matched"


def test_next_stays_on_this_site() -> None:
    assert google.safe_next("/w/abc?tab=1") == "/w/abc?tab=1"
    for bad in ("https://evil.example", "//evil.example", "/\\evil.example", "javascript:alert(1)", "", None):
        assert google.safe_next(bad) == "/w"

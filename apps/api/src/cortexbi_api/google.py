"""Google sign-in (OpenID Connect, authorization code flow with PKCE).

1. ``start`` sends the browser to Google with a random ``state``, ``nonce`` and PKCE challenge,
   kept in a short-lived signed, httpOnly cookie (the "flow cookie").
2. Google sends the browser back to the callback with a code. The callback checks ``state``
   against the cookie, swaps the code (plus the PKCE verifier and client secret) for tokens at
   Google's token endpoint, and checks the ID token's issuer, audience, expiry and nonce.

The ID token comes straight from Google's token endpoint over TLS, never through the browser,
so its signature need not be checked again (OpenID Connect Core 1.0, section 3.1.3.7).
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

from .settings import Settings

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - an endpoint, not a password
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
CALLBACK_PATH = "/api/v1/auth/google/callback"
FLOW_COOKIE = "cbi_google"
FLOW_COOKIE_PATH = "/api/v1/auth/google"
FLOW_TTL = timedelta(minutes=10)
TOKEN_TIMEOUT_SECONDS = 15.0
CLOCK_SKEW_SECONDS = 60


class GoogleSignInError(Exception):
    """Ends the flow; ``code`` goes to the sign-in page, which explains it."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class Flow:
    state: str
    verifier: str
    nonce: str
    next: str
    invite: str | None


@dataclass(frozen=True)
class GoogleAccount:
    sub: str
    email: str
    name: str


def configured(settings: Settings) -> bool:
    return bool(settings.google_client_id and settings.google_client_secret)


def redirect_uri(settings: Settings) -> str:
    return settings.web_url.rstrip("/") + CALLBACK_PATH


def safe_next(value: str | None) -> str:
    """Only a path on this site: never another host ("//evil.example") or a scheme."""
    if not value or not value.startswith("/") or value.startswith(("//", "/\\")) or len(value) > 500:
        return "/w"
    return value


def new_flow(next_path: str | None, invite: str | None) -> Flow:
    return Flow(
        state=secrets.token_urlsafe(24),
        verifier=secrets.token_urlsafe(48),
        nonce=secrets.token_urlsafe(16),
        next=safe_next(next_path),
        invite=invite[:200] if invite else None,
    )


def flow_cookie(flow: Flow, settings: Settings, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    payload = {
        "typ": "google_flow",
        "iss": settings.jwt_issuer,
        "exp": int((now + FLOW_TTL).timestamp()),
        "state": flow.state,
        "verifier": flow.verifier,
        "nonce": flow.nonce,
        "next": flow.next,
        "invite": flow.invite,
    }
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm="HS256")


def read_flow(cookie: str | None, settings: Settings) -> Flow:
    if not cookie:
        raise GoogleSignInError("google_expired", "The sign-in took too long or started in another browser")
    try:
        payload = jwt.decode(
            cookie,
            settings.jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "state", "verifier", "nonce"]},
        )
    except jwt.InvalidTokenError as error:
        raise GoogleSignInError("google_expired", "The sign-in took too long; start again") from error
    if payload.get("typ") != "google_flow":
        raise GoogleSignInError("google_expired")
    return Flow(
        state=payload["state"],
        verifier=payload["verifier"],
        nonce=payload["nonce"],
        next=safe_next(payload.get("next")),
        invite=payload.get("invite"),
    )


def authorize_url(flow: Flow, settings: Settings) -> str:
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(flow.verifier.encode()).digest()).rstrip(b"=").decode()
    )
    query = {
        "client_id": settings.google_client_id or "",
        "redirect_uri": redirect_uri(settings),
        "response_type": "code",
        "scope": "openid email profile",
        "state": flow.state,
        "nonce": flow.nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


async def exchange(
    code: str, flow: Flow, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> GoogleAccount:
    """Swap the code for tokens and read the verified account from the ID token."""
    secret = settings.google_client_secret.get_secret_value() if settings.google_client_secret else ""
    try:
        async with httpx.AsyncClient(transport=transport, timeout=TOKEN_TIMEOUT_SECONDS) as client:
            response = await client.post(
                TOKEN_URL,
                data={
                    "code": code,
                    "client_id": settings.google_client_id or "",
                    "client_secret": secret,
                    "redirect_uri": redirect_uri(settings),
                    "grant_type": "authorization_code",
                    "code_verifier": flow.verifier,
                },
                headers={"Accept": "application/json"},
            )
    except httpx.HTTPError as error:
        raise GoogleSignInError("google_failed", f"Couldn't reach Google: {type(error).__name__}") from error
    if response.status_code != httpx.codes.OK:
        raise GoogleSignInError("google_failed", f"Google refused the sign-in ({response.status_code})")
    id_token = response.json().get("id_token")
    if not isinstance(id_token, str):
        raise GoogleSignInError("google_failed", "Google sent no ID token")
    return account_from_id_token(id_token, flow, settings)


def account_from_id_token(
    id_token: str, flow: Flow, settings: Settings, now: datetime | None = None
) -> GoogleAccount:
    try:
        claims: dict[str, Any] = jwt.decode(id_token, options={"verify_signature": False})
    except jwt.InvalidTokenError as error:
        raise GoogleSignInError("google_failed", "Google's ID token couldn't be read") from error
    stamp = (now or datetime.now(UTC)).timestamp()
    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    problems = [
        ("issuer", claims.get("iss") in ISSUERS),
        ("audience", settings.google_client_id in audiences),
        ("expiry", isinstance(claims.get("exp"), int | float) and claims["exp"] + CLOCK_SKEW_SECONDS > stamp),
        ("nonce", secrets.compare_digest(str(claims.get("nonce", "")), flow.nonce)),
        ("subject", bool(claims.get("sub"))),
    ]
    failed = [name for name, ok in problems if not ok]
    if failed:
        raise GoogleSignInError("google_failed", f"Google's ID token failed its checks: {', '.join(failed)}")
    email = str(claims.get("email") or "").strip().lower()
    if not email or claims.get("email_verified") is not True:
        raise GoogleSignInError("google_unverified", "This Google account's email address isn't verified")
    name = str(claims.get("name") or "").strip() or email.split("@")[0]
    return GoogleAccount(sub=str(claims["sub"]), email=email, name=name[:200])

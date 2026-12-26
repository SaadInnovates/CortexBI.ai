"""Password hashing, access tokens and refresh-token primitives.

* Passwords: argon2id (``argon2-cffi`` defaults), with transparent rehash when
  parameters change.
* Access tokens: short-lived HS256 JWTs (``sub``, ``iat``, ``exp``, ``iss``,
  ``jti``), sent as an httpOnly cookie or ``Authorization: Bearer``.
* Refresh tokens: 256-bit opaque random strings; only their SHA-256 is stored,
  so a database leak does not leak usable tokens. Rotation and reuse
  detection live in :mod:`cortexbi_api.auth.service`.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from .errors import Unauthorized
from .settings import Settings

_hasher = PasswordHasher()
# A real hash of a random password, verified against when the user does not
# exist so login timing does not reveal which emails are registered.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))
ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


@dataclass(frozen=True, slots=True)
class AccessClaims:
    user_id: uuid.UUID
    expires_at: datetime


def create_access_token(user_id: uuid.UUID, settings: Settings, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "iss": settings.jwt_issuer,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=settings.access_token_ttl_seconds)).timestamp()),
        "jti": uuid.uuid4().hex,
        "typ": "access",
    }
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm=ALGORITHM)


def decode_access_token(token: str, settings: Settings) -> AccessClaims:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[ALGORITHM],  # pinned: never accept "none" or a client-chosen algorithm
            issuer=settings.jwt_issuer,
            options={"require": ["sub", "exp", "iat", "iss"]},
        )
        if payload.get("typ") != "access":
            raise Unauthorized("Invalid token type")
        return AccessClaims(
            user_id=uuid.UUID(payload["sub"]), expires_at=datetime.fromtimestamp(payload["exp"], UTC)
        )
    except jwt.ExpiredSignatureError as error:
        raise Unauthorized("Access token expired", code_hint="token_expired") from error
    except (jwt.InvalidTokenError, ValueError) as error:
        raise Unauthorized("Invalid access token") from error


def new_refresh_token() -> tuple[str, str]:
    """Return ``(token, sha256_hex)``; only the hash is persisted."""
    token = secrets.token_urlsafe(32)
    return token, hash_refresh_token(token)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# API keys: "cbi_" + 256 random bits. Like refresh tokens, only the SHA-256 is stored (the key has
# far too much entropy for a fast hash to be guessable); the first 12 characters tell keys apart.
# The password hash of an account with no password (Google-only, or a demo visitor): bcrypt/argon2
# hashes never start with "!", so no password can match it.
NO_PASSWORD = "!google"  # noqa: S105 - a marker, not a password

API_KEY_PREFIX = "cbi_"
API_KEY_SHOWN = 12


def new_api_key() -> tuple[str, str, str]:
    """Return ``(key, prefix, sha256_hex)``; the key is shown once and never stored."""
    key = API_KEY_PREFIX + secrets.token_urlsafe(32)
    return key, key[:API_KEY_SHOWN], hash_api_key(key)


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def is_api_key(token: str) -> bool:
    return token.startswith(API_KEY_PREFIX)

"""Encrypting secrets that users give us (Slack webhook URLs and, later, connection passwords).

Fernet (AES-128-CBC + HMAC-SHA256) keyed from ``SECRETS_ENCRYPTION_KEY``. Production refuses to start
without that key (see settings); development falls back to a key derived from the JWT secret, so local
data stays readable across restarts without extra setup. Ciphertext never leaves the API: responses
carry only a short hint such as the last four characters.
"""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from .settings import Settings

_CONTEXT = b"cortexbi/secrets/v1"


class SecretUnreadableError(RuntimeError):
    """Stored with a different key (rotated or misconfigured): ask the user to enter it again."""


def _fernet(settings: Settings) -> Fernet:
    material = settings.secrets_encryption_key.get_secret_value() or settings.jwt_secret.get_secret_value()
    digest = hashlib.sha256(_CONTEXT + material.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(settings: Settings, plaintext: str) -> str:
    return _fernet(settings).encrypt(plaintext.encode()).decode()


def decrypt(settings: Settings, ciphertext: str) -> str:
    try:
        return _fernet(settings).decrypt(ciphertext.encode()).decode()
    except InvalidToken as error:
        raise SecretUnreadableError("This secret can't be decrypted; enter it again") from error


def hint(secret: str) -> str:
    return f"…{secret[-4:]}" if len(secret) > 8 else "…"

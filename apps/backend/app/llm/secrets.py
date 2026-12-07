"""Encryption for API keys entered in the UI, plus resolution of a provider's key at call time."""

import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings


class SecretStoreUnavailable(Exception):
    pass


def _fernet() -> Fernet:
    secret = get_settings().marketlens_secret_key
    if not secret:
        raise SecretStoreUnavailable("MARKETLENS_SECRET_KEY is not set; cannot store API keys entered in the UI")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as e:
        raise SecretStoreUnavailable("stored API key cannot be decrypted (was MARKETLENS_SECRET_KEY changed?)") from e


def resolve_api_key(encrypted_api_key: str | None, credential_reference: str | None) -> str | None:
    if encrypted_api_key:
        return decrypt(encrypted_api_key)
    if credential_reference:
        return os.environ.get(credential_reference) or None
    return None

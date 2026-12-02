"""Fernet encryption at rest for DB values protected by WT_SECRET_KEY."""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr

ENCRYPTED_PREFIX = "enc:v1:"


class SecretKeyError(Exception):
    """A stored secret cannot be decrypted with WT_SECRET_KEY."""


def _fernet(key: SecretStr) -> Fernet:
    digest = hashlib.sha256(key.get_secret_value().encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def seal_secret(secret: str, key: SecretStr | None) -> str:
    """Encrypt `secret` for DB storage when `key` is set, else return it unchanged."""
    if key is None:
        return secret
    token = _fernet(key).encrypt(secret.encode()).decode()
    return f"{ENCRYPTED_PREFIX}{token}"


def open_secret(stored: str, key: SecretStr | None) -> str:
    """Decrypt an encrypted value. Legacy plaintext values pass through unchanged."""
    if not stored.startswith(ENCRYPTED_PREFIX):
        return stored
    if key is None:
        raise SecretKeyError("WT_SECRET_KEY is required to read the stored secret")
    token = stored.removeprefix(ENCRYPTED_PREFIX).encode()
    try:
        return _fernet(key).decrypt(token).decode()
    except InvalidToken:
        raise SecretKeyError("WT_SECRET_KEY cannot decrypt the stored secret") from None

"""Tests for wt.crypto: Fernet encryption at rest with WT_SECRET_KEY."""

import pytest
from pydantic import SecretStr

from wt import crypto


def test_seal_and_open_secret_with_and_without_key() -> None:
    raw = "my-secret-value"
    key = SecretStr("my-backup-encryption-key")

    assert crypto.seal_secret(raw, None) == raw
    assert crypto.open_secret(raw, None) == raw
    assert crypto.open_secret(raw, key) == raw

    sealed = crypto.seal_secret(raw, key)
    assert sealed.startswith(crypto.ENCRYPTED_PREFIX)
    assert raw not in sealed
    assert crypto.open_secret(sealed, key) == raw


def test_open_encrypted_secret_with_missing_or_wrong_key_fails() -> None:
    sealed = crypto.seal_secret("my-secret-value", SecretStr("right-key"))

    with pytest.raises(crypto.SecretKeyError):
        crypto.open_secret(sealed, None)
    with pytest.raises(crypto.SecretKeyError):
        crypto.open_secret(sealed, SecretStr("wrong-key"))

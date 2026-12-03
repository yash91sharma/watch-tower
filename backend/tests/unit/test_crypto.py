"""Tests for wt.crypto: Fernet encryption at rest with WT_SECRET_KEY."""

import base64
import hashlib

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import Engine
from sqlmodel import Session

from wt import clock, crypto
from wt.db.models import Admin, PushSubscription, Setting

STRONG_KEY = SecretStr("a" * 32)
OTHER_KEY = SecretStr("b" * 32)


def _legacy_seal(raw: str, key: SecretStr) -> str:
    digest = hashlib.sha256(key.get_secret_value().encode()).digest()
    token = Fernet(base64.urlsafe_b64encode(digest)).encrypt(raw.encode()).decode()
    return f"enc:v1:{token}"


def test_seal_and_open_secret_with_and_without_key() -> None:
    raw = "my-secret-value"

    assert crypto.seal_secret(raw, None) == raw
    assert crypto.open_secret(raw, None) == raw
    assert crypto.open_secret(raw, STRONG_KEY) == raw

    sealed = crypto.seal_secret(raw, STRONG_KEY)
    assert sealed.startswith("enc:v2:")
    assert sealed.startswith(crypto.ENCRYPTED_PREFIX)
    assert raw not in sealed
    assert crypto.open_secret(sealed, STRONG_KEY) == raw


def test_open_reads_legacy_v1_ciphertexts() -> None:
    legacy = _legacy_seal("old-totp-secret", STRONG_KEY)

    assert crypto.open_secret(legacy, STRONG_KEY) == "old-totp-secret"
    with pytest.raises(crypto.SecretKeyError):
        crypto.open_secret(legacy, None)
    with pytest.raises(crypto.SecretKeyError):
        crypto.open_secret(legacy, OTHER_KEY)


def test_open_encrypted_secret_with_missing_or_wrong_key_fails() -> None:
    sealed = crypto.seal_secret("my-secret-value", STRONG_KEY)

    with pytest.raises(crypto.SecretKeyError):
        crypto.open_secret(sealed, None)
    with pytest.raises(crypto.SecretKeyError):
        crypto.open_secret(sealed, OTHER_KEY)


def test_reseal_warns_when_secret_key_unset(
    db_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    assert crypto.reseal_secrets(db_engine, None) == 0
    assert "WT_SECRET_KEY is not set" in caplog.text
    assert "openssl rand -base64 32" in caplog.text


def test_reseal_upgrades_plaintext_and_v1_rows_to_v2(db_engine: Engine) -> None:
    now = clock.now()
    with Session(db_engine) as session:
        session.add(
            Admin(
                id=1,
                password_hash="hash",
                totp_secret="plain-totp",
                last_totp_step=0,
            )
        )
        session.add(
            Setting(
                key="vapid",
                value={
                    "public_key": "pub",
                    "private_key": _legacy_seal("old-vapid-priv", STRONG_KEY),
                },
            )
        )
        session.add(
            PushSubscription(
                endpoint_hash="h1",
                endpoint="https://fcm.googleapis.com/fcm/send/1",
                p256dh=_legacy_seal("pub-key", STRONG_KEY),
                auth="plain-auth",
                label="Phone",
                created=now,
            )
        )
        session.commit()

    assert crypto.reseal_secrets(db_engine, STRONG_KEY) == 3
    # Second run is a no-op.
    assert crypto.reseal_secrets(db_engine, STRONG_KEY) == 0

    with Session(db_engine) as session:
        admin = session.get(Admin, 1)
        vapid = session.get(Setting, "vapid")
        sub = session.get(PushSubscription, 1)
    assert admin is not None
    assert admin.totp_secret.startswith("enc:v2:")
    assert crypto.open_secret(admin.totp_secret, STRONG_KEY) == "plain-totp"
    assert vapid is not None
    assert vapid.value["private_key"].startswith("enc:v2:")
    assert (
        crypto.open_secret(vapid.value["private_key"], STRONG_KEY) == "old-vapid-priv"
    )
    assert sub is not None
    assert sub.endpoint.startswith("enc:v2:")
    assert sub.p256dh.startswith("enc:v2:")
    assert sub.auth.startswith("enc:v2:")
    assert (
        crypto.open_secret(sub.endpoint, STRONG_KEY)
        == "https://fcm.googleapis.com/fcm/send/1"
    )
    assert crypto.open_secret(sub.p256dh, STRONG_KEY) == "pub-key"
    assert crypto.open_secret(sub.auth, STRONG_KEY) == "plain-auth"


def test_reseal_logs_error_on_wrong_key_and_handles_empty_db(
    db_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    assert crypto.reseal_secrets(db_engine, STRONG_KEY) == 0

    with Session(db_engine) as session:
        session.add(
            Admin(
                id=1,
                password_hash="hash",
                totp_secret=_legacy_seal("totp", STRONG_KEY),
                last_totp_step=0,
            )
        )
        session.commit()

    assert crypto.reseal_secrets(db_engine, OTHER_KEY) == 0
    assert "Cannot re-seal stored secrets" in caplog.text

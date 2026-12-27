"""Tests for wt.crypto and wt.reseal: encryption at rest with WT_SECRET_KEY."""

import base64
import hashlib

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import Engine
from sqlmodel import Session

from wt import clock, crypto
from wt.db.models import Admin, PushSubscription, Setting
from wt.reseal import reseal_secrets

STRONG_KEY = SecretStr("a" * 32)
OTHER_KEY = SecretStr("b" * 32)


def _legacy_v1_seal(raw: str, key: SecretStr) -> str:
    digest = hashlib.sha256(key.get_secret_value().encode()).digest()
    token = Fernet(base64.urlsafe_b64encode(digest)).encrypt(raw.encode()).decode()
    return f"enc:v1:{token}"


def _legacy_v2_seal(raw: str, key: SecretStr) -> str:
    digest = hashlib.scrypt(
        key.get_secret_value().encode(),
        salt=b"wt-secret-key-v2",
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    token = Fernet(base64.urlsafe_b64encode(digest)).encrypt(raw.encode()).decode()
    return f"enc:v2:{token}"


def test_seal_and_open_secret_with_and_without_key() -> None:
    raw = "my-secret-value"

    assert crypto.seal_secret(raw, None) == raw
    assert crypto.open_secret(raw, None) == raw
    assert crypto.open_secret(raw, STRONG_KEY) == raw

    sealed = crypto.seal_secret(raw, STRONG_KEY)
    sealed_again = crypto.seal_secret(raw, STRONG_KEY)
    assert sealed.startswith("enc:v3:")
    assert sealed.startswith(crypto.ENCRYPTED_PREFIX)
    assert sealed != sealed_again
    assert raw not in sealed
    assert crypto.open_secret(sealed, STRONG_KEY) == raw
    assert crypto.open_secret(sealed_again, STRONG_KEY) == raw


def test_open_reads_legacy_v1_and_v2_ciphertexts() -> None:
    for legacy in (
        _legacy_v1_seal("old-totp-secret", STRONG_KEY),
        _legacy_v2_seal("old-totp-secret", STRONG_KEY),
    ):
        assert crypto.open_secret(legacy, STRONG_KEY) == "old-totp-secret"
        with pytest.raises(crypto.SecretKeyError):
            crypto.open_secret(legacy, None)
        with pytest.raises(crypto.SecretKeyError):
            crypto.open_secret(legacy, OTHER_KEY)


def test_open_encrypted_secret_rejects_bad_key_and_corrupt_payload() -> None:
    sealed = crypto.seal_secret("my-secret-value", STRONG_KEY)

    with pytest.raises(crypto.SecretKeyError):
        crypto.open_secret(sealed, None)
    with pytest.raises(crypto.SecretKeyError):
        crypto.open_secret(sealed, OTHER_KEY)

    # Tampered byte inside ciphertext fails authentication.
    raw_bytes = bytearray(base64.urlsafe_b64decode(sealed.removeprefix("enc:v3:")))
    raw_bytes[-1] ^= 0xFF
    tampered = "enc:v3:" + base64.urlsafe_b64encode(bytes(raw_bytes)).decode()
    with pytest.raises(crypto.SecretKeyError):
        crypto.open_secret(tampered, STRONG_KEY)

    # Truncated and non-base64 payloads fail cleanly.
    short = "enc:v3:" + base64.urlsafe_b64encode(b"short").decode()
    with pytest.raises(crypto.SecretKeyError):
        crypto.open_secret(short, STRONG_KEY)
    with pytest.raises(crypto.SecretKeyError):
        crypto.open_secret("enc:v3:!!!not-base64!!!", STRONG_KEY)


def test_reseal_warns_when_secret_key_unset(
    db_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    assert reseal_secrets(db_engine, None) == 0
    assert "WT_SECRET_KEY is not set" in caplog.text
    assert "openssl rand -base64 32" in caplog.text


def test_reseal_upgrades_plaintext_v1_and_v2_rows_to_v3(db_engine: Engine) -> None:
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
                    "private_key": _legacy_v1_seal("old-vapid-priv", STRONG_KEY),
                },
            )
        )
        session.add(
            PushSubscription(
                endpoint_hash="h1",
                endpoint=_legacy_v2_seal(
                    "https://fcm.googleapis.com/fcm/send/1", STRONG_KEY
                ),
                p256dh=_legacy_v1_seal("pub-key", STRONG_KEY),
                auth="plain-auth",
                label="Phone",
                created=now,
            )
        )
        session.commit()

    assert reseal_secrets(db_engine, STRONG_KEY) == 3
    # Second run is a no-op.
    assert reseal_secrets(db_engine, STRONG_KEY) == 0

    with Session(db_engine) as session:
        admin = session.get(Admin, 1)
        vapid = session.get(Setting, "vapid")
        sub = session.get(PushSubscription, 1)
    assert admin is not None
    assert admin.totp_secret.startswith("enc:v3:")
    assert crypto.open_secret(admin.totp_secret, STRONG_KEY) == "plain-totp"
    assert vapid is not None
    assert vapid.value["private_key"].startswith("enc:v3:")
    assert (
        crypto.open_secret(vapid.value["private_key"], STRONG_KEY) == "old-vapid-priv"
    )
    assert sub is not None
    assert sub.endpoint.startswith("enc:v3:")
    assert sub.p256dh.startswith("enc:v3:")
    assert sub.auth.startswith("enc:v3:")
    assert (
        crypto.open_secret(sub.endpoint, STRONG_KEY)
        == "https://fcm.googleapis.com/fcm/send/1"
    )
    assert crypto.open_secret(sub.p256dh, STRONG_KEY) == "pub-key"
    assert crypto.open_secret(sub.auth, STRONG_KEY) == "plain-auth"


def test_reseal_logs_error_on_wrong_key_and_handles_empty_db(
    db_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    assert reseal_secrets(db_engine, STRONG_KEY) == 0

    with Session(db_engine) as session:
        session.add(
            Admin(
                id=1,
                password_hash="hash",
                totp_secret=_legacy_v2_seal("totp", STRONG_KEY),
                last_totp_step=0,
            )
        )
        session.commit()

    assert reseal_secrets(db_engine, OTHER_KEY) == 0
    assert "Cannot re-seal stored secrets" in caplog.text

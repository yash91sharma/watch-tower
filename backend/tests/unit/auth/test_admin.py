"""Tests for wt.auth.admin: the one admin row (DB)."""

import re
from datetime import UTC, datetime

from sqlalchemy import Engine
from sqlmodel import Session, select

from wt.auth.admin import (
    create_admin,
    load_admin,
    reset_admin,
    update_password_hash,
    use_totp_step,
)
from wt.db.models import AuthSession, Passkey, PushSubscription


def test_no_admin_on_a_new_db(db_engine: Engine) -> None:
    assert load_admin(db_engine) is None


def test_create_admin_saves_the_row(db_engine: Engine) -> None:
    assert create_admin(db_engine, "hash", "SECRET", step=10)

    admin = load_admin(db_engine)
    assert admin is not None
    assert (admin.password_hash, admin.totp_secret, admin.last_totp_step) == (
        "hash",
        "SECRET",
        10,
    )
    assert re.fullmatch(r"[A-Za-z0-9_-]{22}", admin.passkey_user_id)


def test_reset_admin_deletes_admin_sessions_push_and_passkeys(
    db_engine: Engine,
) -> None:
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    create_admin(db_engine, "hash", "SECRET", step=10)
    with Session(db_engine) as session:
        session.add(
            AuthSession(
                token_hash="s1",
                browser_hash="b1",
                created=t0,
                expires=t0,
                last_seen=t0,
                verified_at=t0,
            )
        )
        session.add(
            PushSubscription(
                endpoint_hash="h1",
                endpoint="https://fcm.googleapis.com/fcm/send/1",
                p256dh="p",
                auth="a",
                label="Pixel",
                created=t0,
            )
        )
        session.add(
            Passkey(
                credential_id="dGVzdC1jcmVkLTE",
                public_key="cHVibGljLWtleS0x",
                sign_count=0,
                rp_id="wt.example.com",
                transports=["internal"],
                backed_up=True,
                label="Pixel 10 Pro",
                created=t0,
            )
        )
        session.commit()

    reset_admin(db_engine)

    with Session(db_engine) as session:
        assert load_admin(db_engine) is None
        assert session.exec(select(AuthSession)).all() == []
        assert session.exec(select(PushSubscription)).all() == []
        assert session.exec(select(Passkey)).all() == []


def test_a_second_admin_is_not_created(db_engine: Engine) -> None:
    create_admin(db_engine, "hash", "SECRET", step=10)

    assert not create_admin(db_engine, "other", "OTHER", step=11)
    admin = load_admin(db_engine)
    assert admin is not None
    assert admin.password_hash == "hash"


def test_use_totp_step_saves_a_newer_step(db_engine: Engine) -> None:
    create_admin(db_engine, "hash", "SECRET", step=10)

    assert use_totp_step(db_engine, 11)
    admin = load_admin(db_engine)
    assert admin is not None
    assert admin.last_totp_step == 11


def test_use_totp_step_rejects_the_same_or_an_older_step(db_engine: Engine) -> None:
    create_admin(db_engine, "hash", "SECRET", step=10)

    assert not use_totp_step(db_engine, 10)
    assert not use_totp_step(db_engine, 9)
    admin = load_admin(db_engine)
    assert admin is not None
    assert admin.last_totp_step == 10


def test_update_password_hash_replaces_stored_hash(db_engine: Engine) -> None:
    create_admin(db_engine, "old-hash", "SECRET", step=10)

    update_password_hash(db_engine, "new-hash")
    admin = load_admin(db_engine)
    assert admin is not None
    assert admin.password_hash == "new-hash"

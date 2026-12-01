"""Tests for wt.auth.sessions (clock)."""

from datetime import timedelta

from sqlalchemy import Engine, text
from sqlmodel import Session, select

from wt.auth import sessions
from wt.clock import FakeClock
from wt.db.models import AuthSession


def test_token_is_random_and_32_bytes(db_engine: Engine, clock: FakeClock) -> None:
    first = sessions.create_session(db_engine)
    second = sessions.create_session(db_engine)

    assert first != second
    assert len(first) >= 43


def test_no_plain_token_in_the_db(db_engine: Engine, clock: FakeClock) -> None:
    token = sessions.create_session(db_engine)

    with db_engine.connect() as conn:
        rows = conn.execute(text("SELECT * FROM session")).all()
    assert len(rows) == 1
    assert all(token not in str(value) for value in rows[0])
    assert rows[0].token_hash == sessions.hash_token(token)


def test_new_session_is_valid(db_engine: Engine, clock: FakeClock) -> None:
    token = sessions.create_session(db_engine)

    assert sessions.touch_session(db_engine, token) is True


def test_unknown_token_is_not_valid(db_engine: Engine, clock: FakeClock) -> None:
    assert sessions.touch_session(db_engine, "no-such-token") is False


def test_session_expires_after_30_days_with_no_use(
    db_engine: Engine, clock: FakeClock
) -> None:
    token = sessions.create_session(db_engine)

    clock.advance(timedelta(days=30).total_seconds())

    assert sessions.touch_session(db_engine, token) is False


def test_each_use_moves_the_expiry(db_engine: Engine, clock: FakeClock) -> None:
    token = sessions.create_session(db_engine)

    for _ in range(2):
        clock.advance(timedelta(days=20).total_seconds())
        assert sessions.touch_session(db_engine, token) is True

    with Session(db_engine) as session:
        row = session.exec(select(AuthSession)).one()
    assert row.last_seen == clock.now()
    assert row.expires == clock.now() + timedelta(days=30)


def test_session_cannot_live_past_max_lifetime(
    db_engine: Engine, clock: FakeClock
) -> None:
    token = sessions.create_session(db_engine)
    with Session(db_engine) as session:
        created = session.exec(select(AuthSession)).one().created

    for _ in range(3):
        clock.advance(timedelta(days=29).total_seconds())
        assert sessions.touch_session(db_engine, token) is True

    with Session(db_engine) as session:
        row = session.exec(select(AuthSession)).one()
    assert row.expires == created + sessions.MAX_LIFETIME

    clock.advance(timedelta(days=3).total_seconds())
    assert sessions.touch_session(db_engine, token) is False


def test_delete_all_sessions(db_engine: Engine, clock: FakeClock) -> None:
    first = sessions.create_session(db_engine)
    second = sessions.create_session(db_engine)

    sessions.delete_all_sessions(db_engine)

    assert sessions.touch_session(db_engine, first) is False
    assert sessions.touch_session(db_engine, second) is False


def test_delete_session(db_engine: Engine, clock: FakeClock) -> None:
    token = sessions.create_session(db_engine)
    other = sessions.create_session(db_engine)

    sessions.delete_session(db_engine, token)

    assert sessions.touch_session(db_engine, token) is False
    assert sessions.touch_session(db_engine, other) is True


def test_delete_unknown_session_does_nothing(
    db_engine: Engine, clock: FakeClock
) -> None:
    token = sessions.create_session(db_engine)

    sessions.delete_session(db_engine, "not-a-token")

    assert sessions.touch_session(db_engine, token) is True


def test_is_session_valid_checks_without_extending(
    db_engine: Engine, clock: FakeClock
) -> None:
    token = sessions.create_session(db_engine)
    token_hash = sessions.hash_token(token)
    with Session(db_engine) as session:
        before = session.exec(select(AuthSession)).one().expires

    clock.advance(timedelta(days=5).total_seconds())
    assert sessions.is_session_valid(db_engine, token_hash) is True
    with Session(db_engine) as session:
        assert session.exec(select(AuthSession)).one().expires == before

    clock.advance(timedelta(days=25).total_seconds())
    assert sessions.is_session_valid(db_engine, token_hash) is False
    assert sessions.is_session_valid(db_engine, "missing") is False

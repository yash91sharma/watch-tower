"""Tests for wt.auth.sessions (clock)."""

from datetime import timedelta

from sqlalchemy import Engine, text
from sqlmodel import Session, select

from wt.auth import sessions
from wt.clock import FakeClock
from wt.db.models import AuthSession


def test_tokens_are_random_and_32_bytes(db_engine: Engine, clock: FakeClock) -> None:
    browser_a = sessions.new_browser_token()
    browser_b = sessions.new_browser_token()
    first, _ = sessions.create_session(db_engine, browser_a)
    second, _ = sessions.create_session(db_engine, browser_a)

    assert browser_a != browser_b
    assert len(browser_a) >= 43
    assert first != second
    assert len(first) >= 43


def test_no_plain_tokens_in_the_db(db_engine: Engine, clock: FakeClock) -> None:
    browser = sessions.new_browser_token()
    token, expires = sessions.create_session(db_engine, browser)

    with db_engine.connect() as conn:
        rows = conn.execute(text("SELECT * FROM session")).all()
    assert len(rows) == 1
    assert all(token not in str(value) for value in rows[0])
    assert all(browser not in str(value) for value in rows[0])
    assert rows[0].token_hash == sessions.hash_token(token)
    assert rows[0].browser_hash == sessions.hash_token(browser)
    assert expires == clock.now() + sessions.MAX_IDLE


def test_browser_token_validation() -> None:
    assert sessions.is_valid_browser_token(sessions.new_browser_token()) is True
    assert sessions.is_valid_browser_token(None) is False
    assert sessions.is_valid_browser_token("") is False
    assert sessions.is_valid_browser_token("short") is False
    assert sessions.is_valid_browser_token("x" * 31) is False
    assert sessions.is_valid_browser_token("x" * 32) is True
    assert sessions.is_valid_browser_token("x" * 128) is True
    assert sessions.is_valid_browser_token("x" * 129) is False


def test_new_session_requires_matching_browser_and_tab_tokens(
    db_engine: Engine, clock: FakeClock
) -> None:
    browser = sessions.new_browser_token()
    other_browser = sessions.new_browser_token()
    token, _ = sessions.create_session(db_engine, browser)

    assert sessions.get_valid_session(db_engine, browser, token) is not None
    assert sessions.get_valid_session(db_engine, other_browser, token) is None
    assert sessions.get_valid_session(db_engine, browser, "no-such-token") is None
    assert sessions.touch_session(db_engine, other_browser, token) is None
    assert sessions.touch_session(db_engine, browser, "no-such-token") is None


def test_session_expires_after_5_minutes_with_no_use(
    db_engine: Engine, clock: FakeClock
) -> None:
    browser = sessions.new_browser_token()
    token, _ = sessions.create_session(db_engine, browser)

    clock.advance(timedelta(minutes=5).total_seconds())

    assert sessions.get_valid_session(db_engine, browser, token) is None
    assert sessions.touch_session(db_engine, browser, token) is None


def test_touch_moves_expiry_up_to_5_minutes(
    db_engine: Engine, clock: FakeClock
) -> None:
    browser = sessions.new_browser_token()
    token, _ = sessions.create_session(db_engine, browser)

    for _ in range(3):
        clock.advance(timedelta(minutes=4).total_seconds())
        touched = sessions.touch_session(db_engine, browser, token)
        assert touched is not None
        assert touched.expires == clock.now() + timedelta(minutes=5)

    with Session(db_engine) as session:
        row = session.exec(select(AuthSession)).one()
    assert row.last_seen == clock.now()
    assert row.expires == clock.now() + timedelta(minutes=5)


def test_session_cannot_live_past_12_hour_max_lifetime(
    db_engine: Engine, clock: FakeClock
) -> None:
    browser = sessions.new_browser_token()
    token, _ = sessions.create_session(db_engine, browser)
    with Session(db_engine) as session:
        created = session.exec(select(AuthSession)).one().created

    # Advance 11 hours 58 minutes in 4-minute steps (179 * 4 = 716 min, then +2 min = 718 min).
    for _ in range(179):
        clock.advance(timedelta(minutes=4).total_seconds())
        assert sessions.touch_session(db_engine, browser, token) is not None
    clock.advance(timedelta(minutes=2).total_seconds())
    capped = sessions.touch_session(db_engine, browser, token)

    assert capped is not None
    assert capped.expires == created + sessions.MAX_LIFETIME
    with Session(db_engine) as session:
        row = session.exec(select(AuthSession)).one()
    assert row.expires == created + timedelta(hours=12)

    clock.advance(timedelta(minutes=2).total_seconds())
    assert sessions.touch_session(db_engine, browser, token) is None


def test_two_tabs_sharing_one_browser_token_stay_independent(
    db_engine: Engine, clock: FakeClock
) -> None:
    browser = sessions.new_browser_token()
    tab_one, _ = sessions.create_session(db_engine, browser)
    tab_two, _ = sessions.create_session(db_engine, browser)

    removed_hash = sessions.delete_session(db_engine, browser, tab_one)

    assert removed_hash == sessions.hash_token(tab_one)
    assert sessions.get_valid_session(db_engine, browser, tab_one) is None
    assert sessions.get_valid_session(db_engine, browser, tab_two) is not None


def test_delete_session_ignores_mismatched_browser_or_unknown_token(
    db_engine: Engine, clock: FakeClock
) -> None:
    browser = sessions.new_browser_token()
    other_browser = sessions.new_browser_token()
    token, _ = sessions.create_session(db_engine, browser)

    assert sessions.delete_session(db_engine, other_browser, token) is None
    assert sessions.delete_session(db_engine, browser, "not-a-token") is None
    assert sessions.get_valid_session(db_engine, browser, token) is not None


def test_delete_all_sessions(db_engine: Engine, clock: FakeClock) -> None:
    browser = sessions.new_browser_token()
    first, _ = sessions.create_session(db_engine, browser)
    second, _ = sessions.create_session(db_engine, browser)

    sessions.delete_all_sessions(db_engine)

    assert sessions.touch_session(db_engine, browser, first) is None
    assert sessions.touch_session(db_engine, browser, second) is None


def test_is_session_valid_checks_without_extending(
    db_engine: Engine, clock: FakeClock
) -> None:
    browser = sessions.new_browser_token()
    token, before = sessions.create_session(db_engine, browser)
    browser_hash = sessions.hash_token(browser)
    token_hash = sessions.hash_token(token)

    clock.advance(timedelta(minutes=2).total_seconds())
    assert sessions.is_session_valid(db_engine, browser_hash, token_hash) is True
    assert sessions.is_session_valid(db_engine, "wrong-browser", token_hash) is False
    with Session(db_engine) as session:
        assert session.exec(select(AuthSession)).one().expires == before

    clock.advance(timedelta(minutes=3).total_seconds())
    assert sessions.is_session_valid(db_engine, browser_hash, token_hash) is False
    assert sessions.is_session_valid(db_engine, browser_hash, "missing") is False


def test_step_up_freshness_window_and_verify_session(
    db_engine: Engine, clock: FakeClock
) -> None:
    browser = sessions.new_browser_token()
    token, _ = sessions.create_session(db_engine, browser)
    row = sessions.get_valid_session(db_engine, browser, token)
    assert row is not None
    assert sessions.is_recently_verified(row, clock.now()) is True

    # Keep the session alive past STEP_UP_WINDOW (5 min): still logged in, no longer fresh.
    clock.advance(timedelta(minutes=3).total_seconds())
    touched = sessions.touch_session(db_engine, browser, token)
    assert touched is not None
    assert sessions.is_recently_verified(touched, clock.now()) is True

    clock.advance(timedelta(minutes=2).total_seconds())
    touched = sessions.touch_session(db_engine, browser, token)
    assert touched is not None
    assert sessions.is_recently_verified(touched, clock.now()) is False

    # Re-verification refreshes verified_at and extends expiry.
    verified = sessions.verify_session(db_engine, touched.token_hash)
    assert verified is not None
    expires, verified_until = verified
    assert expires == clock.now() + sessions.MAX_IDLE
    assert verified_until == clock.now() + sessions.STEP_UP_WINDOW

    refreshed = sessions.get_valid_session(db_engine, browser, token)
    assert refreshed is not None
    assert sessions.is_recently_verified(refreshed, clock.now()) is True

    # Unknown or expired session returns None.
    assert sessions.verify_session(db_engine, "missing-hash") is None
    clock.advance(timedelta(minutes=5).total_seconds())
    assert sessions.verify_session(db_engine, refreshed.token_hash) is None

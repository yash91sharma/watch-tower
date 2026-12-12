"""Tests for the uptime check state in wt.health.uptime (pure)."""

from datetime import UTC, datetime, timedelta

from wt.db.models import EventKind
from wt.health.uptime import (
    DOWN_INTERVAL,
    RETRY_DELAY,
    START_GRACE,
    CheckResult,
    UptimeCheck,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)
URL = "http://web:8080/health"
INTERVAL = timedelta(hours=6)
N = 3


def ok(at: datetime) -> CheckResult:
    return CheckResult(ok=True, detail="HTTP 200", time=at)


def fail(at: datetime) -> CheckResult:
    return CheckResult(ok=False, detail="HTTP 502", time=at)


def new_check() -> UptimeCheck:
    return UptimeCheck(URL, next_due=T0)


def go_down(check: UptimeCheck) -> list[EventKind | None]:
    """N failures, each at the due time."""
    return [check.apply(fail(check.next_due), INTERVAL, N) for _ in range(N)]


def test_a_new_check_is_pending_and_due_at_its_time() -> None:
    check = new_check()

    assert check.state == "pending"
    assert check.due(T0 - timedelta(seconds=1)) is False
    assert check.due(T0) is True


def test_a_success_is_up_and_due_after_the_interval() -> None:
    check = new_check()

    assert check.apply(ok(T0), INTERVAL, N) is None

    assert check.state == "up"
    assert check.last == ok(T0)
    assert check.next_due == T0 + INTERVAL


def test_failures_retry_after_60_s_then_down_once() -> None:
    check = new_check()

    changes = go_down(check)

    assert changes == [None, None, EventKind.DOWN]
    assert check.state == "down"
    # Retries: T0, T0 + 60 s, T0 + 120 s. While down: each 30 min.
    assert check.next_due == T0 + 2 * RETRY_DELAY + DOWN_INTERVAL


def test_a_failure_before_n_keeps_the_state() -> None:
    check = new_check()
    check.apply(ok(T0), INTERVAL, N)

    assert check.apply(fail(T0 + INTERVAL), INTERVAL, N) is None

    assert check.state == "up"
    assert check.next_due == T0 + INTERVAL + RETRY_DELAY


def test_a_failure_before_the_first_success_stays_pending() -> None:
    check = new_check()

    assert check.apply(fail(T0), INTERVAL, N) is None

    assert check.state == "pending"
    assert check.last == fail(T0)


def test_a_success_after_down_and_a_new_failure_stays_up() -> None:
    check = new_check()
    go_down(check)
    check.apply(ok(check.next_due), INTERVAL, N)

    check.apply(fail(check.next_due), INTERVAL, N)

    assert check.state == "up"


def test_a_success_during_the_retries_resets_the_count() -> None:
    check = new_check()
    check.apply(fail(T0), INTERVAL, N)
    check.apply(fail(T0 + RETRY_DELAY), INTERVAL, N)

    check.apply(ok(T0 + 2 * RETRY_DELAY), INTERVAL, N)

    assert go_down(check) == [None, None, EventKind.DOWN]


def test_more_failures_while_down_give_no_change() -> None:
    check = new_check()
    go_down(check)

    assert check.apply(fail(check.next_due), INTERVAL, N) is None
    assert check.state == "down"


def test_the_first_success_after_down_gives_up() -> None:
    check = new_check()
    go_down(check)

    assert check.apply(ok(check.next_due), INTERVAL, N) is EventKind.UP
    assert check.state == "up"
    assert check.apply(ok(check.next_due), INTERVAL, N) is None


def test_n_1_gives_down_on_the_first_failure() -> None:
    check = new_check()

    assert check.apply(fail(T0), INTERVAL, 1) is EventKind.DOWN


def test_a_short_interval_while_down_is_kept() -> None:
    check = new_check()
    for _ in range(N):
        check.apply(fail(check.next_due), timedelta(minutes=10), N)

    assert check.next_due == T0 + 2 * RETRY_DELAY + timedelta(minutes=10)


def test_resume_checks_after_the_grace_and_keeps_down() -> None:
    check = new_check()
    go_down(check)
    check.apply(fail(check.next_due), INTERVAL, N)
    start = T0 + timedelta(hours=1)

    check.resume(start)

    assert check.next_due == start + START_GRACE
    assert check.state == "down"
    # The count starts again: N new failures do not give a second DOWN, one success
    # gives UP.
    assert check.apply(ok(check.next_due), INTERVAL, N) is EventKind.UP


def test_resume_resets_the_failure_count() -> None:
    check = new_check()
    check.apply(fail(T0), INTERVAL, N)
    check.apply(fail(T0 + RETRY_DELAY), INTERVAL, N)

    check.resume(T0 + timedelta(minutes=5))

    assert check.apply(fail(check.next_due), INTERVAL, N) is None

"""Tests for wt.auth.limit (clock)."""

from datetime import timedelta

from wt.auth.limit import LoginLimit, WindowLimit
from wt.clock import FakeClock


def fail(limit: LoginLimit, times: int) -> None:
    for _ in range(times):
        limit.failure()


def test_four_failures_do_not_block(clock: FakeClock) -> None:
    limit = LoginLimit()

    fail(limit, 4)

    assert limit.retry_after() is None


def test_five_failures_block_for_15_minutes(clock: FakeClock) -> None:
    limit = LoginLimit()

    fail(limit, 5)

    assert limit.retry_after() == 900
    clock.advance(timedelta(minutes=14, seconds=59).total_seconds())
    assert limit.retry_after() == 1


def test_unblock_after_15_minutes_with_a_new_count(clock: FakeClock) -> None:
    limit = LoginLimit()
    fail(limit, 5)

    clock.advance(timedelta(minutes=15).total_seconds())

    assert limit.retry_after() is None
    fail(limit, 4)
    assert limit.retry_after() is None


def test_retry_after_rounds_up(clock: FakeClock) -> None:
    limit = LoginLimit()
    fail(limit, 5)

    clock.advance(899.5)

    assert limit.retry_after() == 1


def test_success_resets_the_count(clock: FakeClock) -> None:
    limit = LoginLimit()

    fail(limit, 4)
    limit.success()
    fail(limit, 4)

    assert limit.retry_after() is None


def test_reset_clears_a_block(clock: FakeClock) -> None:
    limit = LoginLimit()
    fail(limit, 5)

    limit.success()

    assert limit.retry_after() is None


def test_attempt_allows_only_one_at_a_time() -> None:
    limit = LoginLimit()

    with limit.attempt() as first:
        assert first is True
        with limit.attempt() as second:
            assert second is False

    with limit.attempt() as after:
        assert after is True


def test_window_limit_blocks_after_max_calls_and_recovers(clock: FakeClock) -> None:
    limit = WindowLimit(max_calls=2, window=timedelta(seconds=60))

    assert limit.take() is None
    clock.advance(10)
    assert limit.take() is None
    assert limit.take() == 50

    clock.advance(50)
    assert limit.take() is None


def test_window_limit_waits_at_least_1_second(clock: FakeClock) -> None:
    limit = WindowLimit(max_calls=1, window=timedelta(seconds=60))

    assert limit.take() is None
    clock.advance(59.5)

    assert limit.take() == 1

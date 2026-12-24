"""Tests for wt.logs.impact: the update check (pure)."""

import pytest

from wt.logs.counts import Counts
from wt.logs.impact import Impact, impact


def hour(
    requests: int = 0, errors_5xx: int = 0, *, lines: int = 0, slow: bool = False
) -> Counts:
    """The counts of 1 hour. All requests take 100-250 ms, or 1-2.5 s when slow."""
    durations = [0, 0, 0, 0, requests, 0, 0] if slow else [0, requests, 0, 0, 0, 0, 0]
    return Counts(
        requests=requests,
        status_2xx=requests - errors_5xx,
        status_5xx=errors_5xx,
        errors=lines,
        durations=durations,
    )


def test_more_server_errors_are_worse() -> None:
    result = impact(hour(1000, 2), hour(1000, 41))

    assert result == Impact("Errors 0.2% → 4.1%", worse=True)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        # 2 times higher, but less than 1 point higher.
        (hour(1000, 2), hour(1000, 5)),
        # 1 point higher, but not 2 times higher.
        (hour(100, 5), hour(100, 7)),
    ],
)
def test_small_error_changes_are_not_worse(before: Counts, after: Counts) -> None:
    result = impact(before, after)

    assert result is not None
    assert result.worse is False


def test_slower_responses_are_worse() -> None:
    result = impact(hour(100), hour(100, slow=True))

    assert result == Impact("p95 243 ms → 2.4 s", worse=True)


def test_more_error_lines_are_worse() -> None:
    assert impact(hour(lines=3), hour(lines=13)) == Impact(
        "Error lines 3 → 13", worse=True
    )
    # 3 times more, but less than 10 more.
    assert impact(hour(lines=1), hour(lines=9)) == Impact(
        "Error lines 1 → 9", worse=False
    )


def test_the_label_shows_only_the_worse_values() -> None:
    result = impact(hour(100, 0, lines=50), hour(100, 10, lines=40))

    assert result == Impact("Errors 0.0% → 10.0%", worse=True)


def test_the_label_shows_all_values_when_nothing_is_worse() -> None:
    result = impact(hour(100, 1, lines=4), hour(100, 1, lines=4))

    assert result == Impact(
        "Errors 1.0% → 1.0%, p95 243 ms → 243 ms, Error lines 4 → 4", worse=False
    )


def test_requests_need_20_in_each_hour() -> None:
    assert impact(hour(19), hour(100, 50)) == Impact("Error lines 0 → 0", worse=False)


def test_no_data_gives_no_impact() -> None:
    assert impact(None, hour(100)) is None
    assert impact(hour(100), None) is None


def test_no_p95_when_the_requests_have_no_response_time() -> None:
    """For example WebSocket starts (101)."""
    no_times = Counts(requests=30, status_2xx=30)

    assert impact(no_times, no_times) == Impact(
        "Errors 0.0% → 0.0%, Error lines 0 → 0", worse=False
    )

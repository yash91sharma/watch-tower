"""Unit tests for the counts of a container in one step and the response time percentiles."""

from datetime import UTC, datetime

import pytest

from wt.db.models import DURATION_LIMITS_MS, LogSample, MetricTier
from wt.logs.counts import Counts, duration_range, percentile, sample_counts
from wt.logs.levels import Level


def test_new_counts_are_zero() -> None:
    counts = Counts()

    assert counts.requests == 0
    assert counts.durations == [0] * (len(DURATION_LIMITS_MS) + 1)


def test_lines_by_level() -> None:
    counts = Counts()
    for level in (Level.INFO, None, Level.WARN, Level.ERROR, Level.FATAL):
        counts.add_line(level)

    assert (counts.lines, counts.warnings, counts.errors) == (5, 1, 2)


def test_requests_by_code_group() -> None:
    counts = Counts()
    for status in (200, 204, 301, 404, 401, 403, 500, 502, 503, 504, 101):
        counts.add_request(status, 50)

    assert counts.requests == 11
    assert (
        counts.status_2xx,
        counts.status_3xx,
        counts.status_4xx,
        counts.status_5xx,
    ) == (2, 1, 3, 4)
    assert counts.failed_logins == 2
    assert counts.gateway_errors == 3


def test_websocket_starts_and_long_requests_have_no_response_time() -> None:
    counts = Counts()
    counts.add_request(101, 120_000)
    counts.add_request(200, 61_000)
    counts.add_request(200, 60_000)

    assert counts.requests == 3
    assert sum(counts.durations) == 1
    assert counts.durations[-1] == 1


def test_a_large_upload_has_no_response_time() -> None:
    counts = Counts()
    counts.add_request(200, 8_000, upload_bytes=1_000_001)
    counts.add_request(500, 8_000, upload_bytes=5_000_000)
    counts.add_request(200, 8_000, upload_bytes=1_000_000)

    # WT still counts the request and its status.
    assert (counts.requests, counts.status_2xx, counts.status_5xx) == (3, 2, 1)
    assert counts.durations == [0, 0, 0, 0, 0, 0, 1]


@pytest.mark.parametrize(
    ("ms", "index"),
    [
        (0, 0),
        (100, 0),
        (100.1, 1),
        (250, 1),
        (499, 2),
        (1000, 3),
        (2500, 4),
        (5000, 5),
        (5001, 6),
    ],
)
def test_duration_range(ms: float, index: int) -> None:
    assert duration_range(ms) == index


def test_sum_of_counts() -> None:
    first, second = Counts(), Counts()
    first.add_line(Level.ERROR)
    first.add_request(500, 80)
    second.add_request(200, 300)

    total = Counts.total([first, second])

    assert (total.lines, total.errors, total.requests, total.status_5xx) == (1, 1, 2, 1)
    assert total.durations[0] == 1
    assert total.durations[2] == 1
    assert Counts.total([]) == Counts()


def test_percentiles_from_the_ranges() -> None:
    # 100 requests: 90 up to 100 ms, 10 from 1 s to 2.5 s.
    durations = [90, 0, 0, 0, 10, 0, 0]

    # p50: the 50th request is in the first range (0 to 100 ms), 50/90 of the way.
    assert percentile(durations, 0.5) == pytest.approx(100 * 50 / 90)
    # p95: the 95th request is in the 1 s to 2.5 s range, 5/10 of the way.
    assert percentile(durations, 0.95) == pytest.approx(1750)


def test_percentile_of_no_requests_and_of_the_last_range() -> None:
    assert percentile([0] * 7, 0.95) is None
    # More than 5 s has no upper limit: the percentile is 5 s.
    assert percentile([0, 0, 0, 0, 0, 0, 4], 0.95) == 5000


def test_p75_and_p95() -> None:
    counts = Counts(durations=[70, 0, 0, 0, 30, 0, 0])

    assert counts.p75_ms == pytest.approx(1250)
    assert counts.p95_ms == pytest.approx(2250)
    assert Counts().p75_ms is None


def test_slow_requests_are_in_the_range_of_the_limit_or_above() -> None:
    counts = Counts(durations=[1, 2, 4, 8, 16, 32, 64])

    # The limit is the end of a range: only the ranges above it.
    assert counts.slow_requests(1000) == 16 + 32 + 64
    # WT does not know which requests of the range are above the limit: it counts all.
    assert counts.slow_requests(800) == 8 + 16 + 32 + 64
    assert counts.slow_requests(5000) == 64
    assert counts.slow_requests(8000) == 64


def test_counts_of_a_log_sample_row() -> None:
    row = LogSample(
        container_id=1,
        tier=MetricTier.MINUTE,
        time=datetime(2026, 1, 1, tzinfo=UTC),
        lines=4,
        requests=2,
        durations=[1, 1, 0, 0, 0, 0, 0],
    )

    assert sample_counts(row) == Counts(
        lines=4, requests=2, durations=[1, 1, 0, 0, 0, 0, 0]
    )

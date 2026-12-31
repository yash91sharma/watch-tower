"""The log and access log counts of a container in one step, and the response time
percentiles from the counts of the time ranges (pure).

An average of the p95 of each minute is not the p95 of the hour. The counts of the
ranges give a correct p95 for any time, as Prometheus histograms do.
"""

from bisect import bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from wt.db.models import DURATION_LIMITS_MS, LogSample, empty_durations
from wt.logs.levels import Level, is_error

# WebSocket starts (101) and long requests (live updates, video streams) stay open for a
# long time. They make the percentiles wrong, so they have no response time.
_NO_DURATION_STATUS = 101
_MAX_DURATION_MS = 60_000
# The time of a larger upload shows the speed of the network of the client, not of the app.
# So it has no response time.
_MAX_UPLOAD_BYTES = 1_000_000
FAILED_LOGIN_STATUSES = frozenset({401, 403})
_GATEWAY_ERRORS = frozenset({502, 503, 504})


def duration_range(ms: float) -> int:
    """The index of the range of a response time: up to 100 ms, 250 ms ... more than 5 s."""
    for index, limit in enumerate(DURATION_LIMITS_MS):
        if ms <= limit:
            return index
    return len(DURATION_LIMITS_MS)


@dataclass
class Counts:
    """The same fields as the `log_sample` row."""

    lines: int = 0
    warnings: int = 0
    errors: int = 0
    requests: int = 0
    status_2xx: int = 0
    status_3xx: int = 0
    status_4xx: int = 0
    status_5xx: int = 0
    failed_logins: int = 0
    gateway_errors: int = 0
    durations: list[int] = field(default_factory=empty_durations)

    def add_line(self, level: Level | None) -> None:
        self.lines += 1
        if level is Level.WARN:
            self.warnings += 1
        elif is_error(level):
            self.errors += 1

    def add_request(
        self, status: int, duration_ms: float, upload_bytes: int = 0
    ) -> None:
        self.requests += 1
        group = status // 100
        if group == 2:
            self.status_2xx += 1
        elif group == 3:
            self.status_3xx += 1
        elif group == 4:
            self.status_4xx += 1
        elif group == 5:
            self.status_5xx += 1
        if status in FAILED_LOGIN_STATUSES:
            self.failed_logins += 1
        if status in _GATEWAY_ERRORS:
            self.gateway_errors += 1
        if (
            status != _NO_DURATION_STATUS
            and duration_ms <= _MAX_DURATION_MS
            and upload_bytes <= _MAX_UPLOAD_BYTES
        ):
            self.durations[duration_range(duration_ms)] += 1

    def add(self, other: Counts) -> None:
        self.lines += other.lines
        self.warnings += other.warnings
        self.errors += other.errors
        self.requests += other.requests
        self.status_2xx += other.status_2xx
        self.status_3xx += other.status_3xx
        self.status_4xx += other.status_4xx
        self.status_5xx += other.status_5xx
        self.failed_logins += other.failed_logins
        self.gateway_errors += other.gateway_errors
        self.durations = [
            a + b for a, b in zip(self.durations, other.durations, strict=True)
        ]

    @classmethod
    def total(cls, rows: Iterable[Counts]) -> Counts:
        """The sum of the rows, for example of the minutes of an hour."""
        result = cls()
        for row in rows:
            result.add(row)
        return result

    @property
    def server_error_percent(self) -> float:
        """The part of the requests with a 5xx response (%). 0 with no requests."""
        return self.status_5xx / self.requests * 100 if self.requests else 0.0

    @property
    def p75_ms(self) -> float | None:
        """The p75 response time, for the slow alert. None with no response times."""
        return percentile(self.durations, 0.75)

    @property
    def p95_ms(self) -> float | None:
        """The p95 response time. None with no response times."""
        return percentile(self.durations, 0.95)

    def slow_requests(self, limit_ms: float) -> int:
        """The number of requests in the range that contains the limit and in the ranges
        above it. WT has only the ranges, so some of them can be a little below the limit.
        """
        return sum(self.durations[bisect_right(DURATION_LIMITS_MS, limit_ms) :])


def sample_counts(row: LogSample) -> Counts:
    """The counts of a `log_sample` row."""
    return Counts(
        lines=row.lines,
        warnings=row.warnings,
        errors=row.errors,
        requests=row.requests,
        status_2xx=row.status_2xx,
        status_3xx=row.status_3xx,
        status_4xx=row.status_4xx,
        status_5xx=row.status_5xx,
        failed_logins=row.failed_logins,
        gateway_errors=row.gateway_errors,
        durations=row.durations,
    )


def percentile(durations: Sequence[int], q: float) -> float | None:
    """The response time (ms) under which the part `q` of the requests are, for example
    q=0.95 for p95. WT assumes that the requests of a range are spread evenly in it. The
    last range has no upper limit: it gives 5 s. None if there are no requests.
    """
    total = sum(durations)
    if total == 0:
        return None
    rank = q * total
    seen = 0
    for index, upper in enumerate(DURATION_LIMITS_MS):
        count = durations[index]
        if count and seen + count >= rank:
            lower = DURATION_LIMITS_MS[index - 1] if index else 0
            return lower + (rank - seen) / count * (upper - lower)
        seen += count
    return float(DURATION_LIMITS_MS[-1])


def format_ms(ms: float) -> str:
    """A response time: "243 ms" or "2.4 s"."""
    return f"{int(ms + 0.5)} ms" if ms < 999.5 else f"{ms / 1000:.1f} s"

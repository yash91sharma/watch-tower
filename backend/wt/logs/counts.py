"""The log and access log counts of a container in one step, and the response time
percentiles from the counts of the time ranges (pure).

An average of the p95 of each minute is not the p95 of the hour. The counts of the
ranges give a correct p95 for any time, as Prometheus histograms do.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, fields

from wt.db.models import DURATION_LIMITS_MS, LogSample
from wt.logs.levels import Level, is_error

# WebSocket starts (101) and long requests (live updates, video streams) stay open for a
# long time. They make the p95 wrong, so they have no response time.
_NO_DURATION_STATUS = 101
_MAX_DURATION_MS = 60_000
_FAILED_LOGIN = frozenset({401, 403})
_GATEWAY_ERRORS = frozenset({502, 503, 504})


def _empty_durations() -> list[int]:
    return [0] * (len(DURATION_LIMITS_MS) + 1)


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
    durations: list[int] = field(default_factory=_empty_durations)

    def add_line(self, level: Level | None) -> None:
        self.lines += 1
        if level is Level.WARN:
            self.warnings += 1
        elif is_error(level):
            self.errors += 1

    def add_request(self, status: int, duration_ms: float) -> None:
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
        if status in _FAILED_LOGIN:
            self.failed_logins += 1
        if status in _GATEWAY_ERRORS:
            self.gateway_errors += 1
        if status != _NO_DURATION_STATUS and duration_ms <= _MAX_DURATION_MS:
            self.durations[duration_range(duration_ms)] += 1

    @classmethod
    def total(cls, rows: Iterable[Counts]) -> Counts:
        """The sum of the rows, for example of the minutes of an hour."""
        result = cls()
        for row in rows:
            for item in fields(cls):
                if item.name != "durations":
                    setattr(
                        result,
                        item.name,
                        getattr(result, item.name) + getattr(row, item.name),
                    )
            result.durations = [
                a + b for a, b in zip(result.durations, row.durations, strict=True)
            ]
        return result


def sample_counts(row: LogSample) -> Counts:
    """The counts of a `log_sample` row."""
    return Counts(**{item.name: getattr(row, item.name) for item in fields(Counts)})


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

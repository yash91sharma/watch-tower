"""Uptime check state of one container (pure). The time always comes from the caller.

WT sends an HTTP GET to the URL at the interval. After a failure it checks again after
`RETRY_DELAY`, up to N-1 more times. N failures in a row give `DOWN`. While down, WT
checks each `DOWN_INTERVAL` (or at the interval, if it is shorter). The first success
after `DOWN` gives `UP`.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from wt.db.models import EventKind

# The wait before the next check after a failure that is not the Nth.
RETRY_DELAY = timedelta(seconds=60)
# The longest wait between two checks while the app is down.
DOWN_INTERVAL = timedelta(minutes=30)
# The wait for the first check of a new URL, and after the container starts.
START_GRACE = timedelta(minutes=2)

UptimeState = Literal["pending", "up", "down"]


@dataclass(frozen=True)
class CheckResult:
    ok: bool
    # A short text for the UI and the notification, for example "HTTP 502" or "Timeout".
    detail: str
    time: datetime
    # The end of the certificate. None: no HTTPS, or no connection.
    cert_end: datetime | None = None


@dataclass
class UptimeCheck:
    url: str
    next_due: datetime
    down: bool = False
    # Failures in a row.
    failures: int = 0
    last: CheckResult | None = None
    # True after the first success.
    passed: bool = False

    @property
    def state(self) -> UptimeState:
        """pending: no success and no DOWN yet. A failure before the Nth does not change
        the state."""
        if self.down:
            return "down"
        return "up" if self.passed else "pending"

    def due(self, now: datetime) -> bool:
        return now >= self.next_due

    def apply(
        self, result: CheckResult, interval: timedelta, failures: int
    ) -> EventKind | None:
        """Apply one result. Give `DOWN` or `UP` when the state changes.

        `interval` and `failures` are the interval and N of the container.
        """
        self.last = result
        if result.ok:
            self.passed = True
            self.failures = 0
            self.next_due = result.time + interval
            if self.down:
                self.down = False
                return EventKind.UP
            return None
        self.failures += 1
        if self.failures < failures:
            self.next_due = result.time + RETRY_DELAY
            return None
        self.next_due = result.time + min(interval, DOWN_INTERVAL)
        if self.down:
            return None
        self.down = True
        return EventKind.DOWN

    def resume(self, now: datetime) -> None:
        """The container started. Check after the grace. A down app stays down."""
        self.failures = 0
        self.next_due = now + START_GRACE

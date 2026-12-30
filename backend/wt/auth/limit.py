"""Login limit: after 5 failures, block setup and password login for 15 minutes. Passkey
login has no block.

WT has one admin, so the count is for all clients together. The count is in memory:
a restart of WT clears it.
"""

import math
import threading
from collections import deque
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime, timedelta

from wt import clock

MAX_FAILURES = 5
BLOCK_TIME = timedelta(minutes=15)
PASSKEY_BEGIN_MAX_CALLS = 15
PASSKEY_BEGIN_WINDOW = timedelta(minutes=1)


class LoginLimit:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._attempt_lock = threading.Lock()
        self._failures = 0
        self._blocked_until: datetime | None = None

    @contextmanager
    def attempt(self) -> Generator[bool]:
        """Allow one auth check at a time so concurrent Argon2id calls cannot exhaust RAM."""
        acquired = self._attempt_lock.acquire(blocking=False)
        try:
            yield acquired
        finally:
            if acquired:
                self._attempt_lock.release()

    def retry_after(self) -> int | None:
        """Seconds until the block ends (rounded up), or None if not blocked."""
        with self._lock:
            if self._blocked_until is None:
                return None
            left = (self._blocked_until - clock.now()).total_seconds()
            if left <= 0:
                self._failures = 0
                self._blocked_until = None
                return None
            return math.ceil(left)

    def failure(self) -> None:
        """Count a failed attempt. The fifth one starts the block."""
        with self._lock:
            self._failures += 1
            if self._failures >= MAX_FAILURES:
                self._blocked_until = clock.now() + BLOCK_TIME

    def success(self) -> None:
        """Clear the count and the block."""
        with self._lock:
            self._failures = 0
            self._blocked_until = None


class WindowLimit:
    """Sliding-window call cap (at most `max_calls` inside `window`)."""

    def __init__(
        self,
        max_calls: int = PASSKEY_BEGIN_MAX_CALLS,
        window: timedelta = PASSKEY_BEGIN_WINDOW,
    ) -> None:
        self._lock = threading.Lock()
        self._max_calls = max_calls
        self._window = window
        self._calls: deque[datetime] = deque()

    def take(self) -> int | None:
        """Record one call and return None, or return Retry-After seconds if capped."""
        with self._lock:
            now = clock.now()
            cutoff = now - self._window
            while self._calls and self._calls[0] <= cutoff:
                self._calls.popleft()
            if len(self._calls) >= self._max_calls:
                left = (self._calls[0] + self._window - now).total_seconds()
                return max(1, math.ceil(left))
            self._calls.append(now)
            return None

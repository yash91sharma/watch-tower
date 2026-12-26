"""The log reader: each minute, it reads the new log lines of each container and the
Traefik access log, and saves the counts of the minutes that are over.

WT asks Docker for the lines after the last line that it read (`since` = that time +
1 µs, because Docker also gives a line with the same time as `since`). No connection
stays open. WT does not read lines from before its start. A container that stopped
since the last read gets one last read, so that WT does not lose the lines before a
crash.

A line goes into the minute of its time. A line of a minute that WT already saved (a
late line) goes into the oldest minute that is still open.

The parsing runs in a thread, so that many or long lines do not stop the API and the
other workers.
"""

import asyncio
import logging
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import cast

from sqlalchemy import Engine, func
from sqlmodel import Session, col, select

from wt import clock
from wt.db import local_containers
from wt.db.models import (
    ErrorSource,
    ErrorType,
    ErrorTypeCount,
    LogSample,
    MetricTier,
)
from wt.docker.inventory import Inventory
from wt.docker.types import (
    ContainerInfo,
    ContainerNotFoundError,
    DockerApi,
    DockerUnavailableError,
)
from wt.logs.access import (
    AddressBook,
    ContainerAddresses,
    is_traefik,
    parse_access_line,
)
from wt.logs.counts import Counts, sample_counts
from wt.logs.error_types import MAX_TYPES, error_text, request_text, type_key
from wt.logs.levels import is_error, line_level
from wt.metrics.store import HOUR, HOURS_BACK, QUARTER, QUARTERS_BACK

log = logging.getLogger(__name__)

# The most lines that WT reads from one container in one read.
MAX_LINES = 10_000
MINUTE = timedelta(minutes=1)
_SINCE_STEP = timedelta(microseconds=1)
# WT keeps the failed logins (with the client IP address) this long, for the alert text.
FAILED_LOGIN_AGE = timedelta(minutes=15)
_MAX_FAILED_LOGINS = 1000
NO_ACCESS_LOG = "No access log found. See the README."
# The most unknown hosts in the access log status.
_MAX_HOSTS = 5
# WT shows a backend host that it cannot find for this long.
_UNKNOWN_HOST_AGE = timedelta(hours=1)


@dataclass(frozen=True)
class FailedLogin:
    """A 401 or 403 response."""

    time: datetime
    client_ip: str
    # For example "POST /login".
    request: str


@dataclass
class _Minute:
    """The counts and error types of one container in one minute, before WT saves them."""

    counts: Counts = field(default_factory=Counts)
    # (source, text) -> count.
    errors: dict[tuple[ErrorSource, str], int] = field(
        default_factory=dict[tuple[ErrorSource, str], int]
    )

    def add_error(self, source: ErrorSource, text: str) -> None:
        self.errors[source, text] = self.errors.get((source, text), 0) + 1


def _minute_start(time: datetime) -> datetime:
    return time.replace(second=0, microsecond=0)


class LogReader:
    def __init__(
        self,
        engine: Engine,
        inventory: Inventory,
        docker_factory: Callable[[], DockerApi],
    ) -> None:
        self._engine = engine
        self._inventory = inventory
        self._docker_factory = docker_factory
        self._started = clock.now()
        # Container name -> the time of the last line that WT read.
        self._last_line: dict[str, datetime] = {}
        # The names of the containers that ran at the last read.
        self._running: set[str] = set()
        # (container name, minute start) -> the minute.
        self._open: dict[tuple[str, datetime], _Minute] = {}
        # WT saved all minutes before this time.
        self._saved_until = _minute_start(self._started)
        self._failed_logins: dict[str, list[FailedLogin]] = {}
        self._unknown_hosts: dict[str, datetime] = {}
        # The time of the last Traefik access line. None: WT saw no access line.
        self.last_access_line: datetime | None = None
        # The container of the last access line.
        self.access_source: str | None = None

    def failed_logins(self, name: str) -> list[FailedLogin]:
        """The failed logins of the last 15 minutes of a container, oldest first."""
        start = clock.now() - FAILED_LOGIN_AGE
        return [item for item in self._failed_logins.get(name, []) if item.time > start]

    def unknown_hosts(self) -> list[str]:
        """The backend hosts in the access log of the last hour that are not a
        container (for example an app on an other machine), sorted.
        """
        start = clock.now() - _UNKNOWN_HOST_AGE
        # A copy: the thread of the log read can add a host at the same time.
        hosts = self._unknown_hosts.copy()
        return sorted(host for host, time in hosts.items() if time > start)

    def access_log_label(self) -> str:
        """The access log status for Settings. "Found" needs an access line in the last
        hour.
        """
        start = clock.now() - _UNKNOWN_HOST_AGE
        if self.last_access_line is None or self.last_access_line <= start:
            return NO_ACCESS_LOG
        with Session(self._engine) as session:
            requests = session.exec(
                select(func.coalesce(func.sum(LogSample.requests), 0)).where(
                    LogSample.tier == MetricTier.MINUTE, col(LogSample.time) >= start
                )
            ).one()
        label = (
            f"Access log: found in {self.access_source}. "
            f"{requests:,} {'request' if requests == 1 else 'requests'} in the last hour."
        )
        hosts = self.unknown_hosts()
        if hosts:
            names = ", ".join(hosts[:_MAX_HOSTS])
            more = (
                f" and {len(hosts) - _MAX_HOSTS} more"
                if len(hosts) > _MAX_HOSTS
                else ""
            )
            label += f" Not matched to a container: {names}{more}."
        return label

    async def collect(self) -> None:
        """Read the new lines of all containers, then save the minutes that are over."""
        now = clock.now()
        infos = self._inventory.infos()
        targets = [
            info
            for info in infos
            if info.state == "running" or info.name in self._running
        ]
        self._running = {info.name for info in infos if info.state == "running"}
        book = AddressBook(
            ContainerAddresses(info.name, info.names, info.ips) for info in infos
        )
        read: list[str] = []
        docker = self._docker_factory()
        try:
            for info in targets:
                if await self._read(docker, info, book):
                    read.append(info.name)
        finally:
            await docker.close()
        self._forget_old(now)
        end = _minute_start(now)
        closed = self._close_minutes(read, end)
        await asyncio.to_thread(_save, self._engine, closed, end)

    async def _read(
        self, docker: DockerApi, info: ContainerInfo, book: AddressBook
    ) -> bool:
        """Read the new lines of one container. False if Docker gave an error."""
        since = self._last_line.get(info.name, self._started) + _SINCE_STEP
        try:
            lines = [
                (line.time, line.text)
                async for line in docker.logs(
                    info.id, tail=MAX_LINES + 1, since=since, follow=False, tty=info.tty
                )
                if line.time is not None
            ]
        except ContainerNotFoundError, DockerUnavailableError:
            log.debug("WT cannot read the log of %s", info.name)
            return False
        if len(lines) > MAX_LINES:
            log.warning(
                "%s wrote more than %d lines in a minute. WT counts only the newest.",
                info.name,
                MAX_LINES,
            )
            lines = lines[-MAX_LINES:]
        await asyncio.to_thread(self._parse, info, lines, book)
        return True

    def _parse(
        self, info: ContainerInfo, lines: list[tuple[datetime, str]], book: AddressBook
    ) -> None:
        """Add the lines of one container to the open minutes. It runs in a thread."""
        traefik = is_traefik(info.image)
        for time, text in lines:
            minute = self._minute(info.name, time)
            level = line_level(text)
            minute.counts.add_line(level)
            if is_error(level):
                minute.add_error(ErrorSource.LOG, error_text(text))
            if traefik:
                self._add_access_line(info.name, text, time, book)
        if lines:
            self._last_line[info.name] = lines[-1][0]

    def _minute(self, name: str, time: datetime) -> _Minute:
        start = max(_minute_start(time), self._saved_until)
        return self._open.setdefault((name, start), _Minute())

    def _add_access_line(
        self, source: str, text: str, time: datetime, book: AddressBook
    ) -> None:
        request = parse_access_line(text, time)
        if request is None:
            return
        # The source first: another thread can read the status between the two lines.
        self.access_source = source
        self.last_access_line = time
        name = book.container(request.host)
        if name is None:
            self._unknown_hosts[request.host] = time
            return
        minute = self._minute(name, time)
        minute.counts.add_request(request.status, request.duration_ms)
        if request.status >= 500:
            minute.add_error(
                ErrorSource.REQUEST,
                request_text(request.method, request.path, request.status),
            )
        if request.status in (401, 403):
            items = self._failed_logins.setdefault(name, [])
            items.append(
                FailedLogin(time, request.client_ip, f"{request.method} {request.path}")
            )
            del items[:-_MAX_FAILED_LOGINS]

    def _forget_old(self, now: datetime) -> None:
        start = now - FAILED_LOGIN_AGE
        for name in list(self._failed_logins):
            items = [item for item in self._failed_logins[name] if item.time > start]
            if items:
                self._failed_logins[name] = items
            else:
                del self._failed_logins[name]
        start = now - _UNKNOWN_HOST_AGE
        self._unknown_hosts = {
            host: time for host, time in self._unknown_hosts.items() if time > start
        }

    def _close_minutes(
        self, read: Iterable[str], end: datetime
    ) -> dict[tuple[str, datetime], _Minute]:
        """Remove and give the minutes before `end`. Each container that WT read gets a
        minute, also with no lines.
        """
        for name in read:
            start = self._saved_until
            while start < end:
                self._open.setdefault((name, start), _Minute())
                start += MINUTE
        closed = {key: value for key, value in self._open.items() if key[1] < end}
        for key in closed:
            del self._open[key]
        self._saved_until = max(self._saved_until, end)
        return closed


def _save(
    engine: Engine, minutes: dict[tuple[str, datetime], _Minute], now: datetime
) -> None:
    """Save the minutes, their error types and any due rollup in one transaction."""
    with Session(engine) as session:
        ids = {
            row.name: row.id for row in local_containers(session) if row.id is not None
        }
        for (name, start), minute in minutes.items():
            # The inventory saves a row for each container before WT reads it.
            container_id = ids[name]
            row = _sample(session, container_id, MetricTier.MINUTE, start)
            # A minute that WT saved before a restart gets the new lines too.
            _set_counts(row, Counts.total([sample_counts(row), minute.counts]))
            session.add(row)
            for (source, text), count in minute.errors.items():
                _add_error(session, container_id, source, text, start, count)
            # Make the new error types visible to the next count of MAX_TYPES.
            session.flush()
        _roll_up(session, now)
        session.commit()


def _sample(
    session: Session, container_id: int, tier: MetricTier, time: datetime
) -> LogSample:
    """The saved row of a step, or a new row with all counts 0."""
    return session.get(LogSample, (container_id, tier, time)) or LogSample(
        container_id=container_id, tier=tier, time=time
    )


def _set_counts(row: LogSample, counts: Counts) -> None:
    for name, value in asdict(counts).items():
        setattr(row, name, value)


def _add_error(
    session: Session,
    container_id: int,
    source: ErrorSource,
    text: str,
    minute: datetime,
    count: int,
) -> None:
    key = type_key(text)
    item = session.exec(
        select(ErrorType).where(
            ErrorType.container_id == container_id, ErrorType.key == key
        )
    ).first()
    if item is None:
        known = session.exec(
            select(func.count())
            .select_from(ErrorType)
            .where(ErrorType.container_id == container_id)
        ).one()
        if known >= MAX_TYPES:
            return
        item = ErrorType(
            container_id=container_id,
            source=source,
            key=key,
            text=text,
            first_seen=minute,
            last_seen=minute,
        )
        session.add(item)
        session.flush()
    item.last_seen = max(item.last_seen, minute)
    session.add(item)
    # The flush gave the id to a new type.
    type_id = cast(int, item.id)
    hour = minute.replace(minute=0)
    row = session.get(ErrorTypeCount, (type_id, hour)) or ErrorTypeCount(
        error_type_id=type_id, time=hour, count=0
    )
    row.count += count
    session.add(row)


def _roll_up(session: Session, now: datetime) -> None:
    """At each 15-min boundary, sum the minutes of each quarter of the last hour. At each
    hour, also sum the quarters of each hour of the last 6 hours (as the metrics do).
    """
    if now.minute % 15:
        return
    _roll_window(
        session, MetricTier.MINUTE, MetricTier.QUARTER, QUARTER, QUARTERS_BACK, now
    )
    if now.minute == 0:
        _roll_window(
            session, MetricTier.QUARTER, MetricTier.HOUR, HOUR, HOURS_BACK, now
        )


def _roll_window(
    session: Session,
    source: MetricTier,
    target: MetricTier,
    step: timedelta,
    count: int,
    end: datetime,
) -> None:
    start = end - count * step
    rows = session.exec(
        select(LogSample).where(
            LogSample.tier == source,
            col(LogSample.time) >= start,
            col(LogSample.time) < end,
        )
    )
    groups: dict[tuple[int, datetime], list[Counts]] = {}
    for row in rows:
        bucket = start + ((row.time - start) // step) * step
        groups.setdefault((row.container_id, bucket), []).append(sample_counts(row))
    for (container_id, bucket), items in groups.items():
        row = _sample(session, container_id, target, bucket)
        _set_counts(row, Counts.total(items))
        session.add(row)

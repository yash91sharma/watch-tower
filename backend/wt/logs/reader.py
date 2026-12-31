"""The log reader: each minute, it reads the new log lines of each container and the
Traefik access log, and saves the counts of the minutes that are over.

WT asks Docker for the lines after the last line that it read. No connection stays open.
WT does not read lines from before its start. A container that stopped since the last
read gets one last read, so that WT does not lose the lines before a crash.

Docker reads all lines of `tail` from the disk, also the old ones that it does not send.
So WT asks for a few lines first, and for many only if it needs them (see _few_lines).

A line goes into the minute of its time. A line of a minute that WT already saved (a
late line) goes into the oldest minute that is still open.

The parsing runs in a thread, so that many or long lines do not stop the API and the
other workers. WT parses the lines in batches, so that they do not fill the memory.
"""

import asyncio
import logging
from collections.abc import Callable, Iterable
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Engine, func
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, col, select

from wt import clock
from wt.db.models import ErrorSource, LogSample, MetricTier
from wt.db.samples import HOUR, MINUTE, QUARTER, minute_start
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
from wt.logs.counts import FAILED_LOGIN_STATUSES
from wt.logs.error_types import error_text, request_text
from wt.logs.levels import is_error, line_level
from wt.logs.store import LogMinute, MinuteKey, save_minutes

log = logging.getLogger(__name__)

# The most lines that WT reads from one container in one read.
MAX_LINES = 10_000
# The `tail` of the first try. This is enough for most containers.
FIRST_LINES = 500
# WT parses the lines of a read in batches of this many characters. Thus many long lines
# do not fill the memory.
BATCH_CHARS = 4_000_000
# The most containers that WT reads at the same time. One that hangs does not hold back
# the others.
MAX_READS = 4
# WT keeps the minutes of a failed save this long, to save them later. The rollup of each
# quarter reads the last hour, so it still finds all these minutes.
MAX_UNSAVED = 3 * QUARTER
_SINCE_STEP = timedelta(microseconds=1)
# WT keeps the failed logins (with the client IP address) this long, for the alert text.
FAILED_LOGIN_AGE = timedelta(minutes=15)
_MAX_FAILED_LOGINS = 1000
NO_ACCESS_LOG = "No access log found. See the README."
# The most unknown hosts in the access log status.
_MAX_HOSTS = 5
# WT shows a backend host that it cannot find for this long.
_UNKNOWN_HOST_AGE = HOUR


@dataclass(frozen=True)
class FailedLogin:
    """A 401 or 403 response."""

    time: datetime
    client_ip: str
    # For example "POST /login".
    request: str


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
        # The minutes that are not over.
        self._open: dict[MinuteKey, LogMinute] = {}
        # Traefik lines change the counts of other containers: 1 parse at a time.
        self._parse_lock = asyncio.Lock()
        # WT saved all minutes before this time.
        self._saved_until = minute_start(self._started)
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
        limit = asyncio.Semaphore(MAX_READS)
        docker = self._docker_factory()

        async def read_one(info: ContainerInfo) -> None:
            async with limit:
                if await self._read(docker, info, book):
                    read.append(info.name)

        try:
            async with asyncio.TaskGroup() as group:
                for info in targets:
                    group.create_task(read_one(info))
        finally:
            await docker.close()
        self._forget_old(now)
        await self._save(read, minute_start(now))

    async def _save(self, read: Iterable[str], end: datetime) -> None:
        """Save the minutes before `end`. If this fails (for example the disk is full),
        the next read saves them.
        """
        saved_until = self._saved_until
        closed = self._close_minutes(read, end)
        try:
            await asyncio.to_thread(save_minutes, self._engine, closed, end)
        except OperationalError as error:
            log.error("Cannot save the log counts: %s", error)
            self._saved_until = max(saved_until, end - MAX_UNSAVED)
            self._open |= {
                key: minute
                for key, minute in closed.items()
                if key[1] >= self._saved_until
            }

    async def _read(
        self, docker: DockerApi, info: ContainerInfo, book: AddressBook
    ) -> bool:
        """Read the new lines of one container. False if Docker gave an error: then WT
        keeps the batches that it parsed, and the next read starts after them.
        """
        # Docker also gives a line with the same time as `since`.
        since = self._last_line.get(info.name, self._started) + _SINCE_STEP
        count = size = 0
        batch: list[tuple[datetime, str]] = []
        try:
            few = await self._few_lines(docker, info)
            if few is not None:
                await self._parse_in_thread(info, few, book)
                return True
            async with aclosing(
                docker.logs(
                    info.id, tail=MAX_LINES, since=since, follow=False, tty=info.tty
                )
            ) as lines:
                async for line in lines:
                    if line.time is None:
                        continue
                    count += 1
                    size += len(line.text)
                    batch.append((line.time, line.text))
                    if size >= BATCH_CHARS:
                        await self._parse_in_thread(info, batch, book)
                        batch, size = [], 0
        except ContainerNotFoundError, DockerUnavailableError:
            log.debug("WT cannot read the log of %s", info.name)
            return False
        await self._parse_in_thread(info, batch, book)
        if count >= MAX_LINES:
            log.warning(
                "%s wrote %d lines or more in a minute. WT counts only the newest.",
                info.name,
                MAX_LINES,
            )
        return True

    async def _few_lines(
        self, docker: DockerApi, info: ContainerInfo
    ) -> list[tuple[datetime, str]] | None:
        """The new lines of one container, from a small read. None: WT is not sure that
        these are all new lines.

        The number of lines does not show this: Docker counts each 16 KB of a long line
        as a line of `tail`. So WT also asks for the last line that it read. If the
        answer starts with this line, no line is missing between them.
        """
        last = self._last_line.get(info.name)
        since = last or self._started + _SINCE_STEP
        async with aclosing(
            docker.logs(
                info.id, tail=FIRST_LINES, since=since, follow=False, tty=info.tty
            )
        ) as stream:
            lines = [line async for line in stream]
        if lines and (last is None or lines[0].time != last):
            return None
        return [
            (line.time, line.text)
            for line in lines
            if line.time is not None and line.time > since
        ]

    async def _parse_in_thread(
        self, info: ContainerInfo, lines: list[tuple[datetime, str]], book: AddressBook
    ) -> None:
        async with self._parse_lock:
            await asyncio.to_thread(self._parse, info, lines, book)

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

    def _minute(self, name: str, time: datetime) -> LogMinute:
        start = max(minute_start(time), self._saved_until)
        return self._open.setdefault((name, start), LogMinute())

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
        minute.counts.add_request(
            request.status, request.duration_ms, request.upload_bytes
        )
        if request.status >= 500:
            minute.add_error(
                ErrorSource.REQUEST,
                request_text(request.method, request.path, request.status),
            )
        if request.status in FAILED_LOGIN_STATUSES:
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
    ) -> dict[MinuteKey, LogMinute]:
        """Remove and give the minutes before `end`. Each container that WT read gets a
        minute, also with no lines.
        """
        for name in read:
            start = self._saved_until
            while start < end:
                self._open.setdefault((name, start), LogMinute())
                start += MINUTE
        closed = {key: value for key, value in self._open.items() if key[1] < end}
        for key in closed:
            del self._open[key]
        self._saved_until = max(self._saved_until, end)
        return closed

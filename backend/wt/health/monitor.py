"""Health monitor: applies Docker events to the health state and saves each change.

The Docker workers call it directly (not through the bus, which can drop items):
`on_sync` after each connect, `on_event` for each event. An `oom` event is an alert at
once, if the crash alert of the container is on. The health worker calls `tick`
each 30 s: it finds the restart loops that ended and the crashes with no restart, and
runs the uptime checks that are due. It reloads the settings on `settings`.

The monitor saves each change at once. It puts the notification in a queue, and the
health worker sends the queued notifications one at a time, in order. Thus a slow push
relay does not stop the Docker events or the ticks. When WT stops, `on_stop` gets the
changes that still wait.

Many crashes: WT saves each crash after which Docker started the container again.
`CRASH_COUNT` of them in `CRASH_WINDOW` give one message, and then no more for that time.

Start alert: at each tick, WT saves which containers run. `START_WAIT` after WT starts, or
after it connects to Docker again, it sends one message with all containers that ran before
and do not run now.

Docker alert: with no connection to Docker, WT sees no crash. After `DOCKER_WAIT` it sends
one message, and one more when Docker answers again.

Certificates: an uptime check with HTTPS gives the end of the certificate. `CERT_WARN`
before it, WT sends one message. The saved events show which end dates had a message.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import date, datetime, timedelta

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, col, select

from wt import clock
from wt.bus import Bus
from wt.config import Settings, watch_settings
from wt.db import find_container, local_containers
from wt.db.models import Event, EventKind
from wt.docker.parse import is_excluded
from wt.docker.types import ContainerInfo, DockerEvent
from wt.health.config import HealthConfig, load_health_configs
from wt.health.probe import Probe, make_probe
from wt.health.state import HealthState
from wt.health.uptime import START_GRACE, UptimeCheck
from wt.notify.messages import (
    DOCKER_CONNECTION,
    cert_detail,
    crash_detail,
    join_names,
)

log = logging.getLogger(__name__)

TICK_SECONDS = 30
# The wait after WT starts or connects again, before it looks for the containers that did
# not start.
START_WAIT = timedelta(minutes=5)
# For one or more containers.
NOT_STARTED_DETAIL = (
    "Ran before the server or WT restarted, or before WT lost the connection to Docker. "
    "Does not run now."
)
DOCKER_WAIT = timedelta(minutes=5)
DOCKER_LOST_DETAIL = (
    "Docker did not answer for 5 minutes. WT cannot see if the apps run. Look at the "
    "socket proxy container."
)
CERT_WARN = timedelta(days=14)
CRASH_COUNT = 5
CRASH_WINDOW = timedelta(hours=24)
CRASHED_OFTEN_DETAIL = (
    f"It crashed {CRASH_COUNT} times in 24 hours. Docker started it again each time."
)
# The body of an out-of-memory message. Also for the LLM, which gets the memory limit too.
OOM_DETAIL = (
    "The kernel killed a process of the container: the container used all of its memory "
    "limit, or the server had no free memory."
)

# (container name, change, detail). The detail is the notification body, or None. For
# NOT_STARTED and CERT_ENDS, the name can have more than one container (see `join_names`).
# It can also be DOCKER_CONNECTION.
OnChange = Callable[[str, EventKind, str | None], Awaitable[None]]
OnStop = Callable[[Sequence[tuple[str, EventKind, str | None]]], Awaitable[None]]


class HealthMonitor:
    def __init__(
        self,
        engine: Engine,
        settings: Settings,
        on_change: OnChange | None = None,
        probe: Probe | None = None,
        on_stop: OnStop | None = None,
    ) -> None:
        self._engine = engine
        self._state = HealthState()
        # The uptime check of each container with a URL, by name.
        self._uptime: dict[str, UptimeCheck] = {}
        # False until the first sync after WT started.
        self._synced = False
        # The containers that possibly stopped while WT did not look, and had no event since
        # then. Empty after the start check.
        self._missed_stops: set[str] = set()
        # The time of the next start check. None: nothing to check.
        self._start_check_at: datetime | None = None
        # The time when WT lost Docker. None: WT is connected.
        self._docker_lost_at: datetime | None = None
        self._docker_alerted = False
        self._probe = probe or make_probe(None)
        self.settings = settings
        # Called for each change, after it is saved (health notification).
        self._on_change = on_change
        # Called when WT stops, with the changes that `on_change` did not get.
        self._on_stop = on_stop
        # The changes that send_notifications did not send yet: (name, change, detail).
        self._outbox: asyncio.Queue[tuple[str, EventKind, str | None]] = asyncio.Queue()

    @property
    def _window(self) -> timedelta:
        return timedelta(minutes=self.settings.restart_window_minutes)

    def on_sync(self, infos: list[ContainerInfo]) -> None:
        """Set the baseline after a connect. Find the containers that do not run now."""
        watched = [info for info in infos if not is_excluded(info.labels)]
        ran = {info.name for info in watched if self._state.running(info.name)}
        self._state.baseline(watched)
        stopped = {info.name for info in watched if self._state.stopped(info.name)}
        # At the first sync, only the DB knows which of them ran before.
        missed = stopped & ran if self._synced else stopped
        self._synced = True
        if missed:
            self._missed_stops |= missed
            self._start_check_at = clock.now() + START_WAIT
        if self._docker_alerted:
            self._send(DOCKER_CONNECTION, EventKind.UP, None)
        self._docker_lost_at = None
        self._docker_alerted = False

    def on_disconnect(self) -> None:
        """WT has no connection to Docker. Also for each new try that fails."""
        self._docker_lost_at = self._docker_lost_at or clock.now()

    async def on_event(self, event: DockerEvent) -> None:
        """Apply one event. The events worker sends no events of excluded containers."""
        if event.action in ("start", "die"):
            # WT sees this container again. After a die, the crash alert is for it.
            self._missed_stops.discard(event.name)
        if event.action == "start" and (check := self._uptime.get(event.name)):
            check.resume(event.time)
        changes = self._state.handle(event, self.settings.restart_count, self._window)
        for kind in changes:
            if kind is EventKind.CRASH_RESTARTED:
                await self._count_crash(event.name, event.time)
            else:
                await self._record(event.name, kind, event.time)
        if (
            event.action == "oom"
            and await self._crash_alert_on(event.name)
            and self._state.oom_alert(event.name, event.time)
        ):
            await self._record(
                event.name, EventKind.OUT_OF_MEMORY, event.time, OOM_DETAIL
            )

    async def _count_crash(self, name: str, time: datetime) -> None:
        """Save a crash with a restart. Send the alert if there are too many of them."""
        if not await self._crash_alert_on(name):
            return
        try:
            often = await asyncio.to_thread(_save_crash, self._engine, name, time)
        except SQLAlchemyError as error:
            log.error("Cannot save the crash of %s: %s", name, error)
            return
        if often:
            await self._record(
                name, EventKind.CRASHED_OFTEN, time, CRASHED_OFTEN_DETAIL
            )

    async def _crash_alert_on(self, name: str) -> bool:
        configs = await asyncio.to_thread(
            load_health_configs, self._engine, self.settings
        )
        config = configs.get(name)
        return config is not None and config.crash_wait is not None

    async def tick(self) -> None:
        now = clock.now()
        self._check_docker(now)
        for name, kind in self._state.tick(now, self._window):
            await self._record(name, kind, now)
        configs = await asyncio.to_thread(
            load_health_configs, self._engine, self.settings
        )
        waits = {name: config.crash_wait for name, config in configs.items()}
        for crash in self._state.crashes(now, waits):
            await self._record(crash.name, EventKind.CRASHED, now, crash_detail(crash))
        await self._check_start(waits, now)
        await self._save_running(now)
        await self._run_uptime(configs, now)

    def _check_docker(self, now: datetime) -> None:
        """One message when WT has no connection to Docker for `DOCKER_WAIT`."""
        lost_at = self._docker_lost_at
        if lost_at is None or self._docker_alerted or now - lost_at < DOCKER_WAIT:
            return
        self._docker_alerted = True
        self._send(DOCKER_CONNECTION, EventKind.DOWN, DOCKER_LOST_DETAIL)

    async def _check_start(
        self, waits: Mapping[str, timedelta | None], now: datetime
    ) -> None:
        """`START_WAIT` after WT starts or connects again: one message with the containers
        that ran before and do not run now. Not if the crash alert of the container is off.
        """
        if self._start_check_at is None or now < self._start_check_at:
            return
        self._start_check_at = None
        down, self._missed_stops = self._missed_stops, set()
        down = {
            name
            for name in down
            if waits.get(name) is not None and self._state.stopped(name)
        }
        if not down:
            return
        ran = await asyncio.to_thread(_ran_before, self._engine)
        names = sorted(down & ran)
        for name in names:
            await self._save_event(name, EventKind.NOT_STARTED, now)
        if names:
            self._send(join_names(names), EventKind.NOT_STARTED, NOT_STARTED_DETAIL)

    async def _save_running(self, now: datetime) -> None:
        """Save which containers run. The start check must come first: it reads the old
        values of the containers in `_missed_stops`.
        """
        flags = {
            name: running
            for name, running in self._state.run_flags(now).items()
            if name not in self._missed_stops
        }
        try:
            await asyncio.to_thread(save_running, self._engine, flags)
        except SQLAlchemyError as error:
            log.error("Cannot save which containers run: %s", error)

    def uptime_status(self, name: str) -> UptimeCheck | None:
        """The uptime check of a container. None: no URL (or no tick since it was set)."""
        return self._uptime.get(name)

    async def check_now(self, name: str) -> UptimeCheck | None:
        """Run the uptime check now (the button). It counts like a scheduled check.

        None if the container has no URL or does not run.
        """
        configs = await asyncio.to_thread(
            load_health_configs, self._engine, self.settings
        )
        config = configs.get(name)
        if config is None or config.uptime_url is None or not self._state.running(name):
            return None
        check = self._uptime_check(name, config.uptime_url, clock.now())
        await self._check(name, check, config)
        await self._warn_certificates({name: check}, clock.now())
        return check

    async def _run_uptime(
        self, configs: dict[str, HealthConfig], now: datetime
    ) -> None:
        """Keep one check per URL, and run the checks that are due, all together."""
        for name in [name for name in self._uptime if name not in configs]:
            del self._uptime[name]
        due: list[tuple[str, UptimeCheck, HealthConfig]] = []
        for name, config in configs.items():
            if config.uptime_url is None:
                self._uptime.pop(name, None)
                continue
            check = self._uptime_check(name, config.uptime_url, now)
            if self._state.running(name) and check.due(now):
                due.append((name, check, config))
        await asyncio.gather(*(self._check(*item) for item in due))
        await self._warn_certificates({name: check for name, check, _ in due}, now)

    def _uptime_check(self, name: str, url: str, now: datetime) -> UptimeCheck:
        """The check of `name`. A new or changed URL gets a new check, due after the grace."""
        check = self._uptime.get(name)
        if check is None or check.url != url:
            check = self._uptime[name] = UptimeCheck(url, next_due=now + START_GRACE)
        return check

    async def _check(self, name: str, check: UptimeCheck, config: HealthConfig) -> None:
        result = await self._probe(check.url)
        kind = check.apply(result, config.uptime_interval, config.uptime_failures)
        if kind is not None:
            await self._record(name, kind, result.time, f"{check.url}: {result.detail}")

    async def _warn_certificates(
        self, checks: Mapping[str, UptimeCheck], now: datetime
    ) -> None:
        """One message for the certificates of these checks that end soon. Each end date
        gives one message: the apps often share a certificate.
        """
        ends = {
            name: check.last.cert_end.date()
            for name, check in checks.items()
            if check.last is not None
            and check.last.cert_end is not None
            and check.last.cert_end - now <= CERT_WARN
        }
        if not ends:
            return
        try:
            names = await asyncio.to_thread(_save_cert_ends, self._engine, ends, now)
        except SQLAlchemyError as error:
            # No message: with no saved event, WT would send it at each check.
            log.error("Cannot save the end of a certificate: %s", error)
            return
        if names:
            first = min(ends[name] for name in names)
            self._send(join_names(names), EventKind.CERT_ENDS, cert_detail(first))

    async def _record(
        self, name: str, kind: EventKind, time: datetime, detail: str | None = None
    ) -> None:
        await self._save_event(name, kind, time)
        self._send(name, kind, detail)

    async def _save_event(self, name: str, kind: EventKind, time: datetime) -> None:
        log.info("Container %s: %s", name, kind.value)
        try:
            await asyncio.to_thread(_save_event, self._engine, name, kind, time)
        except SQLAlchemyError as error:
            # For example a full disk. The notification must still go out.
            log.error("Cannot save the %s event of %s: %s", kind.value, name, error)

    def _send(self, name: str, kind: EventKind, detail: str | None) -> None:
        if self._on_change is not None:
            self._outbox.put_nowait((name, kind, detail))

    async def send_notifications(self) -> None:
        """Send the queued changes to `on_change`, one at a time, in order. Run until WT
        stops it (task cancel). Return at once with no `on_change`.
        """
        on_change = self._on_change
        if on_change is None:
            return
        try:
            while True:
                name, kind, detail = await self._outbox.get()
                try:
                    await on_change(name, kind, detail)
                except Exception:
                    # A failed notification must not stop the next ones.
                    log.exception("The notification for %s stopped with an error", name)
        finally:
            waiting = [self._outbox.get_nowait() for _ in range(self._outbox.qsize())]
            if waiting and self._on_stop is not None:
                await self._on_stop(waiting)


def _save_event(engine: Engine, name: str, kind: EventKind, time: datetime) -> None:
    with Session(engine) as session:
        container = find_container(session, name)
        if container is None or container.id is None:
            log.warning(
                "No container row for %s. The %s event is not saved.", name, kind.value
            )
            return
        session.add(Event(container_id=container.id, kind=kind, time=time))
        session.commit()


def _save_crash(engine: Engine, name: str, time: datetime) -> bool:
    """Save a crash with a restart. True if it is number `CRASH_COUNT` in `CRASH_WINDOW`.

    WT saves no crash in `CRASH_WINDOW` after the alert. Thus a container that crashes all
    day adds only some rows.
    """
    with Session(engine) as session:
        container = find_container(session, name)
        if container is None or container.id is None:
            return False
        kinds = session.exec(
            select(Event.kind).where(
                Event.container_id == container.id,
                col(Event.kind).in_(
                    (EventKind.CRASH_RESTARTED, EventKind.CRASHED_OFTEN)
                ),
                col(Event.time) > time - CRASH_WINDOW,
            )
        ).all()
        if EventKind.CRASHED_OFTEN in kinds:
            return False
        session.add(
            Event(container_id=container.id, kind=EventKind.CRASH_RESTARTED, time=time)
        )
        session.commit()
    return len(kinds) + 1 >= CRASH_COUNT


def _save_cert_ends(
    engine: Engine, ends: Mapping[str, date], time: datetime
) -> list[str]:
    """Save an event for each container whose certificate end date has no event yet. Give
    the names of these containers.
    """
    with Session(engine) as session:
        known = set(
            session.exec(
                select(Event.detail).where(Event.kind == EventKind.CERT_ENDS)
            ).all()
        )
        names: list[str] = []
        for row in local_containers(session):
            end = ends.get(row.name)
            if row.id is None or end is None or end.isoformat() in known:
                continue
            names.append(row.name)
            session.add(
                Event(
                    container_id=row.id,
                    kind=EventKind.CERT_ENDS,
                    time=time,
                    detail=end.isoformat(),
                )
            )
        session.commit()
    return sorted(names)


def _ran_before(engine: Engine) -> set[str]:
    """The containers that ran when WT looked last."""
    with Session(engine) as session:
        return {row.name for row in local_containers(session) if row.was_running}


def save_running(engine: Engine, flags: Mapping[str, bool]) -> None:
    """Save the run state of these containers. It writes only the changes."""
    with Session(engine) as session:
        for row in local_containers(session):
            running = flags.get(row.name)
            if running is not None and running != row.was_running:
                row.was_running = running
                session.add(row)
        session.commit()


async def run_health(monitor: HealthMonitor, engine: Engine, bus: Bus) -> None:
    """Tick each 30 s, send the queued notifications, and reload N and M when the
    settings change.
    """

    async def tick_loop() -> None:
        while True:
            await clock.sleep(TICK_SECONDS)
            await monitor.tick()

    async def apply(settings: Settings) -> None:
        monitor.settings = settings

    # A TaskGroup: when one task fails, it stops the other task too.
    async with asyncio.TaskGroup() as group:
        group.create_task(tick_loop())
        group.create_task(monitor.send_notifications())
        group.create_task(watch_settings(engine, bus, apply))

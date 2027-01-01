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

Start alert: at each tick, WT saves which containers run. `START_WAIT` after WT starts, it
sends one message with all containers that ran before and do not run now.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timedelta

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
from wt.notify.messages import crash_detail, join_names

log = logging.getLogger(__name__)

TICK_SECONDS = 30
# The wait after WT starts, before it looks for the containers that did not start.
START_WAIT = timedelta(minutes=5)
# For one or more containers.
NOT_STARTED_DETAIL = "Ran before the server or WT restarted, and does not run now."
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
# NOT_STARTED, the name can have more than one container (see `join_names`).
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
        # The time of the first sync after WT started.
        self._synced_at: datetime | None = None
        # The containers that did not run at the first sync and had no start since then.
        # Empty after the start check.
        self._down_at_start: set[str] = set()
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
        """Set the baseline after a connect. No change."""
        watched = [info for info in infos if not is_excluded(info.labels)]
        self._state.baseline(watched)
        if self._synced_at is None:
            self._synced_at = clock.now()
            self._down_at_start = {
                info.name for info in watched if self._state.stopped(info.name)
            }

    async def on_event(self, event: DockerEvent) -> None:
        """Apply one event. The events worker sends no events of excluded containers."""
        if event.action == "start":
            self._down_at_start.discard(event.name)
            if check := self._uptime.get(event.name):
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

    async def _check_start(
        self, waits: Mapping[str, timedelta | None], now: datetime
    ) -> None:
        """Once, `START_WAIT` after WT starts: one message with the containers that ran
        before and do not run now. Not if the crash alert of the container is off.
        """
        if self._synced_at is None or now - self._synced_at < START_WAIT:
            return
        down, self._down_at_start = self._down_at_start, set()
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
        values of the containers that did not run when WT started.
        """
        flags = {
            name: running
            for name, running in self._state.run_flags(now).items()
            if name not in self._down_at_start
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

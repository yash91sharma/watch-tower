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
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timedelta

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from wt import clock
from wt.bus import Bus
from wt.config import Settings, watch_settings
from wt.db import find_container
from wt.db.models import Event, EventKind
from wt.docker.parse import is_excluded
from wt.docker.types import ContainerInfo, DockerEvent
from wt.health.config import HealthConfig, load_health_configs
from wt.health.probe import Probe, make_probe
from wt.health.state import HealthState
from wt.health.uptime import START_GRACE, UptimeCheck
from wt.notify.messages import crash_detail

log = logging.getLogger(__name__)

TICK_SECONDS = 30
# The body of an out-of-memory message. Also for the LLM, which gets the memory limit too.
OOM_DETAIL = (
    "The kernel killed a process of the container: the container used all of its memory "
    "limit, or the server had no free memory."
)

# (container name, change, detail). The detail is the notification body, or None.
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
        self._state.baseline([info for info in infos if not is_excluded(info.labels)])

    async def on_event(self, event: DockerEvent) -> None:
        """Apply one event. The events worker sends no events of excluded containers."""
        if event.action == "start" and (check := self._uptime.get(event.name)):
            check.resume(event.time)
        changes = self._state.handle(event, self.settings.restart_count, self._window)
        for kind in changes:
            await self._record(event.name, kind, event.time)
        if (
            event.action == "oom"
            and await self._crash_alert_on(event.name)
            and self._state.oom_alert(event.name, event.time)
        ):
            await self._record(
                event.name, EventKind.OUT_OF_MEMORY, event.time, OOM_DETAIL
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
        await self._run_uptime(configs, now)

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
        log.info("Container %s: %s", name, kind.value)
        try:
            await asyncio.to_thread(_save_event, self._engine, name, kind, time)
        except SQLAlchemyError as error:
            # For example a full disk. The notification must still go out.
            log.error("Cannot save the %s event of %s: %s", kind.value, name, error)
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

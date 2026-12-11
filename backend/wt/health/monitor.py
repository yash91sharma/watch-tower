"""Health monitor: applies Docker events to the health state and saves each change.

The Docker workers call it directly (not through the bus, which can drop items):
`on_sync` after each connect, `on_event` for each event. The health worker calls `tick`
each 30 s: it finds the restart loops that ended and the crashes with no restart, and
runs the uptime checks that are due. It reloads the settings on `settings`.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from sqlalchemy import Engine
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

# (container name, change, detail). The detail is the notification body, or None.
OnChange = Callable[[str, EventKind, str | None], Awaitable[None]]


class HealthMonitor:
    def __init__(
        self,
        engine: Engine,
        settings: Settings,
        on_change: OnChange | None = None,
        probe: Probe | None = None,
    ) -> None:
        self._engine = engine
        self._state = HealthState()
        # The uptime check of each container with a URL, by name.
        self._uptime: dict[str, UptimeCheck] = {}
        self._probe = probe or make_probe(None)
        self._excluded: set[str] = set()
        self.settings = settings
        # Called for each change, after it is saved (health notification).
        self._on_change = on_change

    @property
    def _window(self) -> timedelta:
        return timedelta(minutes=self.settings.restart_window_minutes)

    def on_sync(self, infos: list[ContainerInfo]) -> None:
        """Set the baseline after a connect. No change."""
        self._excluded = {info.name for info in infos if is_excluded(info.labels)}
        self._state.baseline(
            [info for info in infos if info.name not in self._excluded]
        )

    async def on_event(self, event: DockerEvent) -> None:
        if event.name in self._excluded:
            return
        if event.action == "start" and (check := self._uptime.get(event.name)):
            check.resume(event.time)
        changes = self._state.handle(event, self.settings.restart_count, self._window)
        for kind in changes:
            await self._record(event.name, kind, event.time)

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
        await asyncio.to_thread(_save_event, self._engine, name, kind, time)
        if self._on_change is not None:
            try:
                await self._on_change(name, kind, detail)
            except Exception:
                # A failed notification must not stop the Docker events or the ticks.
                log.exception("The notification for %s stopped with an error", name)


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
    """Tick each 30 s. Reload N and M when the settings change."""

    async def tick_loop() -> None:
        while True:
            await clock.sleep(TICK_SECONDS)
            await monitor.tick()

    async def apply(settings: Settings) -> None:
        monitor.settings = settings

    # A TaskGroup: when one task fails, it stops the other task too.
    async with asyncio.TaskGroup() as group:
        group.create_task(tick_loop())
        group.create_task(watch_settings(engine, bus, apply))

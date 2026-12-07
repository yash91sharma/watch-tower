"""Health monitor: applies Docker events to the health state and saves each change.

The Docker workers call it directly (not through the bus, which can drop items):
`on_sync` after each connect, `on_event` for each event. The health worker calls `tick`
each 30 s to find the restart loops that ended, and reloads N and M on `settings`.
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
from wt.health.state import HealthState

log = logging.getLogger(__name__)

TICK_SECONDS = 30

# (container name, change)
OnChange = Callable[[str, EventKind], Awaitable[None]]


class HealthMonitor:
    def __init__(
        self, engine: Engine, settings: Settings, on_change: OnChange | None = None
    ) -> None:
        self._engine = engine
        self._state = HealthState()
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
        changes = self._state.handle(event, self.settings.restart_count, self._window)
        for kind in changes:
            await self._record(event.name, kind, event.time)

    async def tick(self) -> None:
        now = clock.now()
        for name, kind in self._state.tick(now, self._window):
            await self._record(name, kind, now)

    async def _record(self, name: str, kind: EventKind, time: datetime) -> None:
        log.info("Container %s: %s", name, kind.value)
        await asyncio.to_thread(_save_event, self._engine, name, kind, time)
        if self._on_change is not None:
            try:
                await self._on_change(name, kind)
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

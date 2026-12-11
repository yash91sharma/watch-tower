"""The effective health check config of each container: its overrides, else the Settings."""

from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import Engine
from sqlmodel import Session

from wt.config import Settings
from wt.db import local_containers
from wt.db.models import Container


@dataclass(frozen=True)
class HealthConfig:
    # None: no uptime check.
    uptime_url: str | None
    uptime_interval: timedelta
    # N: failures in a row before "down".
    uptime_failures: int
    # X: the wait for a restart before "crashed". None: the crash alert is off.
    crash_wait: timedelta | None


def health_config(row: Container, settings: Settings) -> HealthConfig:
    """The config of one container. A None override uses the Settings value."""

    def pick[T](override: T | None, default: T) -> T:
        return default if override is None else override

    crash_on = pick(row.crash_alert, settings.crash_alert)
    crash_wait = pick(row.crash_wait_minutes, settings.crash_wait_minutes)
    return HealthConfig(
        uptime_url=row.uptime_url,
        uptime_interval=timedelta(
            minutes=pick(row.uptime_interval_minutes, settings.uptime_interval_minutes)
        ),
        uptime_failures=pick(row.uptime_failures, settings.uptime_failures),
        crash_wait=timedelta(minutes=crash_wait) if crash_on else None,
    )


def load_health_configs(engine: Engine, settings: Settings) -> dict[str, HealthConfig]:
    """The config of each watched container (not `wt.enable=false`), by name."""
    with Session(engine) as session:
        return {
            row.name: health_config(row, settings)
            for row in local_containers(session)
            if row.enabled
        }

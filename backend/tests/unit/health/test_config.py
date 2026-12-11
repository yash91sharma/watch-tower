"""Tests for the effective health check config of each container in wt.health.config."""

from datetime import timedelta

from sqlalchemy import Engine
from sqlmodel import Session

from wt.config import Settings
from wt.db import LOCAL_HOST_ID
from wt.db.models import Container
from wt.health.config import HealthConfig, health_config, load_health_configs

SETTINGS = Settings(
    uptime_interval_minutes=60,
    uptime_failures=2,
    crash_alert=True,
    crash_wait_minutes=7,
)


def test_no_overrides_use_the_settings() -> None:
    row = Container(host_id=LOCAL_HOST_ID, name="web")

    assert health_config(row, SETTINGS) == HealthConfig(
        uptime_url=None,
        uptime_interval=timedelta(minutes=60),
        uptime_failures=2,
        crash_wait=timedelta(minutes=7),
    )


def test_the_overrides_win() -> None:
    row = Container(
        host_id=LOCAL_HOST_ID,
        name="web",
        uptime_url="http://web:8080/health",
        uptime_interval_minutes=30,
        uptime_failures=1,
        crash_alert=True,
        crash_wait_minutes=1,
    )

    assert health_config(row, SETTINGS) == HealthConfig(
        uptime_url="http://web:8080/health",
        uptime_interval=timedelta(minutes=30),
        uptime_failures=1,
        crash_wait=timedelta(minutes=1),
    )


def test_crash_alert_off_has_no_wait() -> None:
    off_row = Container(host_id=LOCAL_HOST_ID, name="web", crash_alert=False)
    default_row = Container(host_id=LOCAL_HOST_ID, name="web")
    off_settings = Settings(crash_alert=False)

    assert health_config(off_row, SETTINGS).crash_wait is None
    assert health_config(default_row, off_settings).crash_wait is None
    # An override "on" wins over the Settings "off".
    on_row = Container(host_id=LOCAL_HOST_ID, name="web", crash_alert=True)
    assert health_config(on_row, off_settings).crash_wait == timedelta(minutes=5)


def test_load_gives_the_watched_containers_by_name(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        session.add(Container(host_id=LOCAL_HOST_ID, name="web", uptime_failures=4))
        session.add(Container(host_id=LOCAL_HOST_ID, name="secret", enabled=False))
        session.commit()

    configs = load_health_configs(db_engine, SETTINGS)

    assert list(configs) == ["web"]
    assert configs["web"].uptime_failures == 4

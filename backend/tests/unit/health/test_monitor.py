"""Tests for wt.health.monitor (clock)."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, col, select

from tests.factories import make_info
from tests.wait import wait_until
from wt.bus import Bus, Topic
from wt.clock import FakeClock
from wt.config import Settings, save_settings
from wt.db import LOCAL_HOST_ID
from wt.db.models import Container, Event, EventKind
from wt.docker.types import DockerEvent, EventAction
from wt.health.monitor import (
    CRASHED_OFTEN_DETAIL,
    DOCKER_LOST_DETAIL,
    NOT_STARTED_DETAIL,
    OOM_DETAIL,
    TICK_SECONDS,
    HealthMonitor,
    run_health,
)
from wt.health.state import OOM_QUIET
from wt.health.uptime import (
    DOWN_INTERVAL,
    RETRY_DELAY,
    START_GRACE,
    CheckResult,
)
from wt.notify.messages import DOCKER_CONNECTION, cert_detail

pytestmark = pytest.mark.anyio


def add_container(engine: Engine, name: str = "web") -> None:
    with Session(engine) as session:
        session.add(Container(host_id=LOCAL_HOST_ID, name=name))
        session.commit()


def event_rows(engine: Engine) -> list[tuple[str, EventKind]]:
    with Session(engine) as session:
        statement = (
            select(Container.name, Event.kind).join(Container).order_by(col(Event.id))
        )
        return [(name, EventKind(kind)) for name, kind in session.exec(statement)]


@asynccontextmanager
async def sending(monitor: HealthMonitor) -> AsyncGenerator[None]:
    """Run the notification sender of `monitor` (in WT, run_health runs it)."""
    task = asyncio.create_task(monitor.send_notifications())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def restart(monitor: HealthMonitor, clock: FakeClock) -> None:
    await monitor.on_event(DockerEvent("die", "id-1", "web", clock.now(), None))
    clock.advance(1)
    await monitor.on_event(DockerEvent("start", "id-1", "web", clock.now(), None))
    clock.advance(10)


async def test_restart_loop_then_quiet_gives_two_event_rows(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_container(db_engine)
    monitor = HealthMonitor(db_engine, Settings())
    for _ in range(3):
        await restart(monitor, clock)

    await monitor.tick()
    clock.advance(timedelta(minutes=10).total_seconds())
    await monitor.tick()

    assert event_rows(db_engine) == [
        ("web", EventKind.RESTART_LOOP),
        ("web", EventKind.RECOVERED_LOOP),
    ]


async def test_health_events_are_saved(db_engine: Engine, clock: FakeClock) -> None:
    add_container(db_engine)
    monitor = HealthMonitor(db_engine, Settings())

    await monitor.on_event(
        DockerEvent("health_status", "id-1", "web", clock.now(), "unhealthy")
    )
    await monitor.on_event(
        DockerEvent("health_status", "id-1", "web", clock.now(), "healthy")
    )

    assert event_rows(db_engine) == [
        ("web", EventKind.BECAME_UNHEALTHY),
        ("web", EventKind.RECOVERED_HEALTH),
    ]


async def test_on_sync_sets_the_baseline_and_skips_excluded(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_container(db_engine)
    add_container(db_engine, "secret")
    monitor = HealthMonitor(db_engine, Settings())

    monitor.on_sync(
        [
            make_info(docker_id="id-1", health="unhealthy"),
            make_info("secret", docker_id="id-2", excluded=True, health="unhealthy"),
        ]
    )
    await monitor.on_event(
        DockerEvent("health_status", "id-1", "web", clock.now(), "healthy")
    )
    await monitor.on_event(
        DockerEvent("health_status", "id-2", "secret", clock.now(), "healthy")
    )

    assert event_rows(db_engine) == [("web", EventKind.RECOVERED_HEALTH)]


async def test_a_container_excluded_at_sync_is_watched_after_a_recreate(
    db_engine: Engine, clock: FakeClock
) -> None:
    # The events worker sends no events of excluded containers. So an event after the
    # sync comes from a recreate with no wt.enable=false label.
    add_container(db_engine, "secret")
    monitor = HealthMonitor(db_engine, Settings())
    monitor.on_sync([make_info("secret", docker_id="id-2", excluded=True)])

    await monitor.on_event(DockerEvent("start", "id-3", "secret", clock.now(), None))
    await monitor.on_event(
        DockerEvent("health_status", "id-3", "secret", clock.now(), "unhealthy")
    )

    assert event_rows(db_engine) == [("secret", EventKind.BECAME_UNHEALTHY)]


async def test_new_settings_change_n(db_engine: Engine, clock: FakeClock) -> None:
    add_container(db_engine)
    monitor = HealthMonitor(db_engine, Settings())

    monitor.settings = Settings(restart_count=2)
    for _ in range(2):
        await restart(monitor, clock)

    assert event_rows(db_engine) == [("web", EventKind.RESTART_LOOP)]


async def test_worker_ticks_every_30_seconds_and_reloads_on_settings(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_container(db_engine)
    bus = Bus()
    monitor = HealthMonitor(db_engine, Settings())
    for _ in range(3):
        await restart(monitor, clock)
    start = clock.now()
    task = asyncio.create_task(run_health(monitor, db_engine, bus))
    try:
        await wait_until(lambda: bus.subscriber_count > 0)
        save_settings(db_engine, Settings(restart_window_minutes=1))
        bus.publish(Topic.SETTINGS)
        await wait_until(
            lambda: (
                monitor.settings.restart_window_minutes == 1
                and len(event_rows(db_engine)) >= 2
            )
        )
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert monitor.settings.restart_window_minutes == 1
    assert (clock.now() - start).total_seconds() % TICK_SECONDS == 0
    assert event_rows(db_engine)[-1] == ("web", EventKind.RECOVERED_LOOP)


async def test_change_for_a_container_with_no_row_is_not_saved(
    db_engine: Engine, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    monitor = HealthMonitor(db_engine, Settings())

    await monitor.on_event(
        DockerEvent("health_status", "id-1", "ghost", clock.now(), "unhealthy")
    )

    assert event_rows(db_engine) == []
    assert "No container row for ghost" in caplog.text


async def test_on_change_gets_each_change(db_engine: Engine, clock: FakeClock) -> None:
    add_container(db_engine)
    changes: list[tuple[str, EventKind]] = []

    async def on_change(name: str, kind: EventKind, detail: str | None) -> None:
        changes.append((name, kind))

    monitor = HealthMonitor(db_engine, Settings(), on_change=on_change)

    async with sending(monitor):
        await monitor.on_event(
            DockerEvent("health_status", "id-1", "web", clock.now(), "unhealthy")
        )
        await monitor.on_event(
            DockerEvent("health_status", "id-1", "web", clock.now(), "unhealthy")
        )
        await wait_until(lambda: len(changes) > 0)

    assert changes == [("web", EventKind.BECAME_UNHEALTHY)]


async def test_a_slow_notification_does_not_stop_the_events(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_container(db_engine)
    release = asyncio.Event()
    changes = Changes()

    async def slow(name: str, kind: EventKind, detail: str | None) -> None:
        await release.wait()
        await changes(name, kind, detail)

    monitor = HealthMonitor(db_engine, Settings(), on_change=slow)

    async with sending(monitor):
        async with asyncio.timeout(1):
            await monitor.on_event(
                DockerEvent("health_status", "id-1", "web", clock.now(), "unhealthy")
            )
            await monitor.on_event(
                DockerEvent("health_status", "id-1", "web", clock.now(), "healthy")
            )
        assert changes.calls == []
        release.set()
        await wait_until(lambda: len(changes.calls) == 2)

    assert event_rows(db_engine) == [
        ("web", EventKind.BECAME_UNHEALTHY),
        ("web", EventKind.RECOVERED_HEALTH),
    ]
    # One at a time, in order.
    assert [kind for _, kind, _ in changes.calls] == [
        EventKind.BECAME_UNHEALTHY,
        EventKind.RECOVERED_HEALTH,
    ]


async def test_the_worker_sends_the_notifications(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_container(db_engine)
    changes = Changes()
    monitor = HealthMonitor(db_engine, Settings(), on_change=changes)
    task = asyncio.create_task(run_health(monitor, db_engine, Bus()))
    try:
        await monitor.on_event(
            DockerEvent("health_status", "id-1", "web", clock.now(), "unhealthy")
        )
        await wait_until(lambda: len(changes.calls) > 0)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert changes.calls == [("web", EventKind.BECAME_UNHEALTHY, None)]


class BrokenMonitor(HealthMonitor):
    async def tick(self) -> None:
        raise RuntimeError("tick failed")


async def test_a_failed_tick_also_stops_the_settings_watch(
    db_engine: Engine, clock: FakeClock
) -> None:
    bus = Bus()

    with pytest.RaisesGroup(pytest.RaisesExc(RuntimeError, match="tick failed")):
        await run_health(BrokenMonitor(db_engine, Settings()), db_engine, bus)

    assert bus.subscriber_count == 0


async def test_a_failed_on_change_is_logged_and_the_event_is_saved(
    db_engine: Engine, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    add_container(db_engine)

    async def broken(name: str, kind: EventKind, detail: str | None) -> None:
        raise RuntimeError("notify failed")

    monitor = HealthMonitor(db_engine, Settings(), on_change=broken)

    async with sending(monitor):
        await monitor.on_event(
            DockerEvent("health_status", "id-1", "web", clock.now(), "unhealthy")
        )
        await monitor.on_event(
            DockerEvent("health_status", "id-1", "web", clock.now(), "healthy")
        )
        # The sender continues after an error.
        await wait_until(lambda: caplog.text.count("notify failed") == 2)

    assert event_rows(db_engine) == [
        ("web", EventKind.BECAME_UNHEALTHY),
        ("web", EventKind.RECOVERED_HEALTH),
    ]
    assert "The notification for web stopped with an error" in caplog.text


# Crash alert.


class Changes:
    """Records each on_change call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, EventKind, str | None]] = []

    async def __call__(self, name: str, kind: EventKind, detail: str | None) -> None:
        self.calls.append((name, kind, detail))


def add_row(engine: Engine, row: Container) -> None:
    with Session(engine) as session:
        session.add(row)
        session.commit()


async def crash(monitor: HealthMonitor, clock: FakeClock, code: int = 3) -> None:
    await monitor.on_event(DockerEvent("start", "id-1", "web", clock.now(), None))
    await monitor.on_event(
        DockerEvent("die", "id-1", "web", clock.now(), None, exit_code=code)
    )


async def test_a_crash_with_no_restart_gives_crashed_then_runs_again(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_container(db_engine)
    changes = Changes()
    monitor = HealthMonitor(db_engine, Settings(), on_change=changes)
    async with sending(monitor):
        await crash(monitor, clock)

        clock.advance(timedelta(minutes=4).total_seconds())
        await monitor.tick()
        clock.advance(timedelta(minutes=1).total_seconds())
        await monitor.tick()
        await monitor.on_event(DockerEvent("start", "id-1", "web", clock.now(), None))
        await wait_until(lambda: len(changes.calls) == 2)

    assert event_rows(db_engine) == [
        ("web", EventKind.CRASHED),
        ("web", EventKind.CRASH_RECOVERED),
    ]
    assert changes.calls == [
        ("web", EventKind.CRASHED, "Exit code 3. It did not start in 5 min."),
        ("web", EventKind.CRASH_RECOVERED, None),
    ]


async def test_the_crash_alert_uses_the_container_override(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_row(db_engine, Container(host_id=LOCAL_HOST_ID, name="web", crash_alert=False))
    monitor = HealthMonitor(db_engine, Settings())
    await crash(monitor, clock)

    clock.advance(timedelta(hours=1).total_seconds())
    await monitor.tick()

    assert event_rows(db_engine) == []


async def test_the_crash_alert_uses_the_new_settings(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_container(db_engine)
    monitor = HealthMonitor(db_engine, Settings())
    await crash(monitor, clock)

    monitor.settings = Settings(crash_wait_minutes=1)
    clock.advance(timedelta(minutes=1).total_seconds())
    await monitor.tick()

    assert event_rows(db_engine) == [("web", EventKind.CRASHED)]


# Out-of-memory alert.


async def oom(monitor: HealthMonitor, clock: FakeClock) -> None:
    await monitor.on_event(DockerEvent("oom", "id-1", "web", clock.now(), None))


async def test_an_oom_with_a_fast_restart_gives_one_alert_at_once(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_container(db_engine)
    changes = Changes()
    monitor = HealthMonitor(db_engine, Settings(), on_change=changes)
    async with sending(monitor):
        for _ in range(2):
            await oom(monitor, clock)
            await crash(monitor, clock, code=137)
            await monitor.on_event(
                DockerEvent("start", "id-1", "web", clock.now(), None)
            )
            clock.advance(60)
        await monitor.tick()
        await wait_until(lambda: len(changes.calls) > 0)

    assert changes.calls == [("web", EventKind.OUT_OF_MEMORY, OOM_DETAIL)]
    # WT also saves each crash, for the count of the day.
    assert event_rows(db_engine) == [
        ("web", EventKind.OUT_OF_MEMORY),
        ("web", EventKind.CRASH_RESTARTED),
        ("web", EventKind.CRASH_RESTARTED),
    ]


async def test_an_oom_of_a_child_process_gives_an_alert(
    db_engine: Engine, clock: FakeClock
) -> None:
    # The container continues to run: there is no die.
    add_container(db_engine)
    monitor = HealthMonitor(db_engine, Settings())

    await oom(monitor, clock)
    clock.advance(OOM_QUIET.total_seconds())
    await oom(monitor, clock)

    assert event_rows(db_engine) == [("web", EventKind.OUT_OF_MEMORY)] * 2


async def test_an_oom_with_no_restart_also_gives_the_crash_alert(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_container(db_engine)
    changes = Changes()
    monitor = HealthMonitor(db_engine, Settings(), on_change=changes)
    async with sending(monitor):
        await oom(monitor, clock)
        await monitor.on_event(
            DockerEvent("die", "id-1", "web", clock.now(), None, exit_code=137)
        )
        clock.advance(timedelta(minutes=5).total_seconds())
        await monitor.tick()
        await wait_until(lambda: len(changes.calls) == 2)

    assert changes.calls == [
        ("web", EventKind.OUT_OF_MEMORY, OOM_DETAIL),
        (
            "web",
            EventKind.CRASHED,
            "Exit code 137. It did not start in 5 min. Out of memory.",
        ),
    ]


async def test_the_crash_alert_switch_also_stops_the_oom_alert(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_container(db_engine)
    monitor = HealthMonitor(db_engine, Settings(crash_alert=False))

    await oom(monitor, clock)
    assert event_rows(db_engine) == []

    # An oom with no alert does not start the quiet time.
    monitor.settings = Settings(crash_alert=True)
    await oom(monitor, clock)
    assert event_rows(db_engine) == [("web", EventKind.OUT_OF_MEMORY)]


@pytest.mark.parametrize(("override", "count"), [(True, 1), (False, 0)])
async def test_the_oom_alert_uses_the_container_override(
    db_engine: Engine, clock: FakeClock, override: bool, count: int
) -> None:
    row = Container(host_id=LOCAL_HOST_ID, name="web", crash_alert=override)
    add_row(db_engine, row)
    monitor = HealthMonitor(db_engine, Settings(crash_alert=not override))

    await oom(monitor, clock)

    assert len(event_rows(db_engine)) == count


# Uptime check.

URL = "http://web:8080/health"


class FakeProbe:
    """Gives the next result (ok or not) and records the URLs."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.ok = True
        self.cert_end: datetime | None = None
        self.urls: list[str] = []

    async def __call__(self, url: str) -> CheckResult:
        self.urls.append(url)
        detail = "HTTP 200" if self.ok else "HTTP 502"
        return CheckResult(
            ok=self.ok, detail=detail, time=self.clock.now(), cert_end=self.cert_end
        )


def set_url(engine: Engine, url: str | None, name: str = "web") -> None:
    with Session(engine) as session:
        row = session.exec(select(Container).where(Container.name == name)).first()
        if row is None:
            row = Container(host_id=LOCAL_HOST_ID, name=name)
        row.uptime_url = url
        session.add(row)
        session.commit()


async def uptime_monitor(
    engine: Engine, clock: FakeClock, settings: Settings | None = None
) -> tuple[HealthMonitor, FakeProbe, Changes]:
    """A monitor with a running `web` that has URL, after the first tick."""
    set_url(engine, URL)
    fake, changes = FakeProbe(clock), Changes()
    monitor = HealthMonitor(
        engine, settings or Settings(), on_change=changes, probe=fake
    )
    monitor.on_sync([make_info(docker_id="id-1", state="running")])
    await monitor.tick()
    return monitor, fake, changes


async def advance_and_tick(
    monitor: HealthMonitor, clock: FakeClock, delta: timedelta
) -> None:
    clock.advance(delta.total_seconds())
    await monitor.tick()


async def test_a_new_url_is_checked_after_the_grace(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor, fake, _ = await uptime_monitor(db_engine, clock)
    assert fake.urls == []
    status = monitor.uptime_status("web")
    assert status is not None
    assert status.state == "pending"

    await advance_and_tick(monitor, clock, START_GRACE)

    assert fake.urls == [URL]
    assert status.state == "up"
    assert event_rows(db_engine) == []


async def test_n_failures_give_down_then_a_success_gives_up(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor, fake, changes = await uptime_monitor(db_engine, clock)
    fake.ok = False

    async with sending(monitor):
        await advance_and_tick(monitor, clock, START_GRACE)
        await advance_and_tick(monitor, clock, RETRY_DELAY)
        await advance_and_tick(monitor, clock, RETRY_DELAY)
        fake.ok = True
        await advance_and_tick(monitor, clock, DOWN_INTERVAL)
        await wait_until(lambda: len(changes.calls) == 2)

    assert len(fake.urls) == 4
    assert changes.calls == [
        ("web", EventKind.DOWN, f"{URL}: HTTP 502"),
        ("web", EventKind.UP, f"{URL}: HTTP 200"),
    ]
    assert event_rows(db_engine) == [("web", EventKind.DOWN), ("web", EventKind.UP)]


async def test_the_interval_comes_from_the_settings(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor, fake, _ = await uptime_monitor(
        db_engine, clock, Settings(uptime_interval_minutes=30)
    )
    await advance_and_tick(monitor, clock, START_GRACE)

    await advance_and_tick(monitor, clock, timedelta(minutes=29))
    assert len(fake.urls) == 1
    await advance_and_tick(monitor, clock, timedelta(minutes=1))
    assert len(fake.urls) == 2


async def test_no_check_while_the_container_does_not_run(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor, fake, _ = await uptime_monitor(db_engine, clock)
    await monitor.on_event(
        DockerEvent("die", "id-1", "web", clock.now(), None, exit_code=0)
    )

    await advance_and_tick(monitor, clock, timedelta(hours=1))

    assert fake.urls == []


async def test_a_start_checks_again_after_the_grace(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor, fake, _ = await uptime_monitor(db_engine, clock)
    await advance_and_tick(monitor, clock, START_GRACE)

    await monitor.on_event(DockerEvent("start", "id-1", "web", clock.now(), None))
    await advance_and_tick(monitor, clock, START_GRACE)

    assert len(fake.urls) == 2


async def test_a_removed_url_stops_the_check(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor, fake, _ = await uptime_monitor(db_engine, clock)

    set_url(db_engine, None)
    await advance_and_tick(monitor, clock, START_GRACE)

    assert fake.urls == []
    assert monitor.uptime_status("web") is None


async def test_a_changed_url_starts_a_new_check(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor, _, _ = await uptime_monitor(db_engine, clock)
    await advance_and_tick(monitor, clock, START_GRACE)

    set_url(db_engine, "http://web:8080/other")
    await monitor.tick()
    status = monitor.uptime_status("web")

    assert status is not None
    assert (status.url, status.state) == ("http://web:8080/other", "pending")


async def test_check_now_probes_at_once_and_counts(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor, fake, changes = await uptime_monitor(
        db_engine, clock, Settings(uptime_failures=1)
    )
    fake.ok = False

    async with sending(monitor):
        status = await monitor.check_now("web")
        await wait_until(lambda: len(changes.calls) > 0)

    assert status is not None
    assert status.state == "down"
    assert fake.urls == [URL]
    assert changes.calls == [("web", EventKind.DOWN, f"{URL}: HTTP 502")]


async def test_check_now_uses_a_url_that_the_tick_did_not_see(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor, fake, _ = await uptime_monitor(db_engine, clock)
    set_url(db_engine, "http://web:8080/new")

    status = await monitor.check_now("web")

    assert status is not None
    assert fake.urls == ["http://web:8080/new"]


async def test_check_now_with_no_url_or_not_running_gives_none(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor, fake, _ = await uptime_monitor(db_engine, clock)
    set_url(db_engine, None, name="db")
    monitor.on_sync(
        [
            make_info(docker_id="id-1", state="exited"),
            make_info("db", docker_id="id-2", state="running"),
        ]
    )

    assert await monitor.check_now("web") is None
    assert await monitor.check_now("db") is None
    assert await monitor.check_now("ghost") is None
    assert fake.urls == []


async def test_a_container_that_wt_does_not_watch_now_loses_its_check(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor, fake, _ = await uptime_monitor(db_engine, clock)
    with Session(db_engine) as session:
        row = session.exec(select(Container).where(Container.name == "web")).one()
        row.enabled = False
        session.add(row)
        session.commit()

    await advance_and_tick(monitor, clock, START_GRACE)

    assert monitor.uptime_status("web") is None
    assert fake.urls == []


async def test_a_change_that_wt_cannot_save_is_still_sent(
    db_engine: Engine, clock: FakeClock, request: pytest.FixtureRequest
) -> None:
    add_container(db_engine)
    request.getfixturevalue("full_disk")
    sent: list[tuple[str, EventKind]] = []

    async def on_change(name: str, kind: EventKind, detail: str | None) -> None:
        sent.append((name, kind))

    monitor = HealthMonitor(db_engine, Settings(), on_change)
    async with sending(monitor):
        await monitor.on_event(
            DockerEvent("health_status", "id-1", "web", clock.now(), "unhealthy")
        )
        await wait_until(lambda: bool(sent))

    assert sent == [("web", EventKind.BECAME_UNHEALTHY)]


# Containers that did not start again with WT (for example after a server restart).

Change = tuple[str, EventKind, str | None]


def sync_with(monitor: HealthMonitor, **states: str) -> None:
    """A sync with these containers: name=state."""
    monitor.on_sync(
        [make_info(name, docker_id=name, state=state) for name, state in states.items()]
    )


async def ticks(
    monitor: HealthMonitor, clock: FakeClock, minutes: float
) -> list[Change]:
    """Tick for this time, as the worker does. Give the changes that WT sends."""
    changes: list[Change] = []
    for _ in range(int(minutes * 60 / TICK_SECONDS)):
        clock.advance(TICK_SECONDS)
        await monitor.tick()
    changes += queued(monitor)
    return changes


def queued(monitor: HealthMonitor) -> list[Change]:
    outbox = monitor._outbox  # pyright: ignore[reportPrivateUsage]
    return [outbox.get_nowait() for _ in range(outbox.qsize())]


def new_monitor(engine: Engine, settings: Settings | None = None) -> HealthMonitor:
    async def on_change(name: str, kind: EventKind, detail: str | None) -> None:
        raise AssertionError("The test reads the queue")

    return HealthMonitor(engine, settings or Settings(), on_change=on_change)


async def stop_by_hand(monitor: HealthMonitor, clock: FakeClock, name: str) -> None:
    steps: list[tuple[EventAction, int | None]] = [
        ("kill", None),
        ("die", 0),
        ("stop", None),
    ]
    for action, code in steps:
        await monitor.on_event(
            DockerEvent(action, name, name, clock.now(), None, exit_code=code)
        )


async def run_before(
    engine: Engine, clock: FakeClock, *names: str, settings: Settings | None = None
) -> HealthMonitor:
    """WT ran for some time with these running containers. Its monitor."""
    for name in names:
        add_container(engine, name)
    monitor = new_monitor(engine, settings)
    sync_with(monitor, **dict.fromkeys(names, "running"))
    assert await ticks(monitor, clock, 1) == []
    return monitor


async def test_containers_that_did_not_start_give_one_message(
    db_engine: Engine, clock: FakeClock
) -> None:
    await run_before(db_engine, clock, "db", "git", "web")
    clock.advance(60)

    after = new_monitor(db_engine)
    sync_with(after, web="running", git="exited", db="exited")

    assert await ticks(after, clock, 4.5) == []
    assert await ticks(after, clock, 0.5) == [
        ("db, git", EventKind.NOT_STARTED, NOT_STARTED_DETAIL)
    ]
    assert event_rows(db_engine) == [
        ("db", EventKind.NOT_STARTED),
        ("git", EventKind.NOT_STARTED),
    ]
    assert await ticks(after, clock, 30) == []


async def test_the_next_wt_start_does_not_send_the_message_again(
    db_engine: Engine, clock: FakeClock
) -> None:
    await run_before(db_engine, clock, "git")
    second = new_monitor(db_engine)
    sync_with(second, git="exited")
    assert len(await ticks(second, clock, 10)) == 1

    third = new_monitor(db_engine)
    sync_with(third, git="exited")

    assert await ticks(third, clock, 10) == []


async def test_docker_stops_all_containers_some_seconds_before_wt(
    db_engine: Engine, clock: FakeClock
) -> None:
    # A server restart: the events are the same as the events of a manual stop.
    before = await run_before(db_engine, clock, "git")
    await stop_by_hand(before, clock, "git")
    await ticks(before, clock, 0.5)

    after = new_monitor(db_engine)
    sync_with(after, git="exited")

    assert await ticks(after, clock, 5) == [
        ("git", EventKind.NOT_STARTED, NOT_STARTED_DETAIL)
    ]


async def test_a_container_that_the_admin_stopped_gives_no_message(
    db_engine: Engine, clock: FakeClock
) -> None:
    before = await run_before(db_engine, clock, "git")
    await stop_by_hand(before, clock, "git")
    await ticks(before, clock, 3)

    after = new_monitor(db_engine)
    sync_with(after, git="exited")

    assert await ticks(after, clock, 10) == []


async def test_a_container_that_starts_late_gives_no_message(
    db_engine: Engine, clock: FakeClock
) -> None:
    await run_before(db_engine, clock, "git")
    after = new_monitor(db_engine)
    sync_with(after, git="created")
    await ticks(after, clock, 2)
    await after.on_event(DockerEvent("start", "git", "git", clock.now(), None))

    # The admin stops it then. This is no start problem.
    await stop_by_hand(after, clock, "git")

    assert await ticks(after, clock, 10) == []


async def test_a_container_that_the_admin_removes_gives_no_message(
    db_engine: Engine, clock: FakeClock
) -> None:
    await run_before(db_engine, clock, "git")
    after = new_monitor(db_engine)
    sync_with(after, git="exited")
    await after.on_event(DockerEvent("destroy", "git", "git", clock.now(), None))

    assert await ticks(after, clock, 10) == []


async def test_a_container_that_wt_did_not_see_run_gives_no_message(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_container(db_engine, "git")
    monitor = new_monitor(db_engine)
    sync_with(monitor, git="exited")

    assert await ticks(monitor, clock, 10) == []


async def test_the_crash_alert_switch_also_stops_the_start_message(
    db_engine: Engine, clock: FakeClock
) -> None:
    await run_before(db_engine, clock, "git")
    after = new_monitor(db_engine, Settings(crash_alert=False))
    sync_with(after, git="exited")

    assert await ticks(after, clock, 10) == []


async def test_wt_restarts_before_the_crash_alert(
    db_engine: Engine, clock: FakeClock
) -> None:
    before = await run_before(db_engine, clock, "git")
    await before.on_event(
        DockerEvent("die", "git", "git", clock.now(), None, exit_code=1)
    )
    # Longer than the 2 minutes of a manual stop, shorter than the crash wait.
    assert await ticks(before, clock, 4) == []

    after = new_monitor(db_engine)
    sync_with(after, git="exited")

    assert await ticks(after, clock, 5) == [
        ("git", EventKind.NOT_STARTED, NOT_STARTED_DETAIL)
    ]


async def test_wt_restarts_after_the_crash_alert(
    db_engine: Engine, clock: FakeClock
) -> None:
    before = await run_before(db_engine, clock, "git")
    await before.on_event(
        DockerEvent("die", "git", "git", clock.now(), None, exit_code=1)
    )
    assert len(await ticks(before, clock, 8)) == 1

    after = new_monitor(db_engine)
    sync_with(after, git="exited")

    assert await ticks(after, clock, 10) == []


async def test_a_container_that_stopped_while_wt_had_no_docker_gives_one_message(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor = await run_before(db_engine, clock, "git", "web")
    monitor.on_disconnect()
    assert await ticks(monitor, clock, 4) == []
    sync_with(monitor, git="exited", web="running")

    assert await ticks(monitor, clock, 4.5) == []
    assert await ticks(monitor, clock, 0.5) == [
        ("git", EventKind.NOT_STARTED, NOT_STARTED_DETAIL)
    ]
    sync_with(monitor, git="exited", web="running")
    assert await ticks(monitor, clock, 10) == []


async def test_a_new_docker_connection_gives_no_message_for_an_old_stop(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor = await run_before(db_engine, clock, "git", "web")
    await stop_by_hand(monitor, clock, "git")
    sync_with(monitor, git="exited", web="running")

    assert await ticks(monitor, clock, 10) == []


async def test_a_stop_during_the_sync_is_no_missed_stop(
    db_engine: Engine, clock: FakeClock
) -> None:
    # The event stream opens before the sync, so the events of the stop come after it.
    monitor = await run_before(db_engine, clock, "git")
    sync_with(monitor, git="exited")
    await stop_by_hand(monitor, clock, "git")

    assert await ticks(monitor, clock, 10) == []


async def test_docker_that_does_not_answer_gives_one_message_and_its_end(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor = await run_before(db_engine, clock, "web")
    monitor.on_disconnect()

    assert await ticks(monitor, clock, 4.5) == []
    monitor.on_disconnect()  # WT tried again.
    assert await ticks(monitor, clock, 0.5) == [
        (DOCKER_CONNECTION, EventKind.DOWN, DOCKER_LOST_DETAIL)
    ]
    assert await ticks(monitor, clock, 60) == []

    sync_with(monitor, web="running")
    assert queued(monitor) == [(DOCKER_CONNECTION, EventKind.UP, None)]
    # It is no event of a container.
    assert event_rows(db_engine) == []


async def test_a_short_docker_fault_gives_no_message(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor = await run_before(db_engine, clock, "web")
    for _ in range(3):
        monitor.on_disconnect()
        assert await ticks(monitor, clock, 4) == []
        sync_with(monitor, web="running")

    assert await ticks(monitor, clock, 10) == []


async def test_a_run_state_that_wt_cannot_save_does_not_stop_the_tick(
    db_engine: Engine,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def full(*_: object) -> None:
        raise OperationalError("UPDATE", {}, Exception("disk is full"))

    monkeypatch.setattr("wt.health.monitor.save_running", full)

    await run_before(db_engine, clock, "git")

    assert "Cannot save which containers run" in caplog.text


# Many crashes in a day, with a restart by Docker after each one.


async def crash_and_restart(
    monitor: HealthMonitor, clock: FakeClock, times: int, minutes: float
) -> list[Change]:
    """A crash each `minutes`. Docker starts the container again at once."""
    for _ in range(times):
        await crash(monitor, clock)
        clock.advance(1)
        await monitor.on_event(DockerEvent("start", "id-1", "web", clock.now(), None))
        clock.advance(minutes * 60 - 1)
        await monitor.tick()
    return queued(monitor)


OFTEN = ("web", EventKind.CRASHED_OFTEN, CRASHED_OFTEN_DETAIL)


async def test_five_crashes_in_a_day_give_one_message(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_container(db_engine)
    monitor = new_monitor(db_engine)

    assert await crash_and_restart(monitor, clock, 4, 60) == []
    assert await crash_and_restart(monitor, clock, 1, 60) == [OFTEN]
    assert event_rows(db_engine) == [
        *[("web", EventKind.CRASH_RESTARTED)] * 5,
        ("web", EventKind.CRASHED_OFTEN),
    ]


async def test_a_crash_each_six_minutes_gives_one_message_a_day(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_container(db_engine)
    monitor = new_monitor(db_engine)

    assert await crash_and_restart(monitor, clock, 240, 6) == [OFTEN]
    assert await crash_and_restart(monitor, clock, 240, 6) == [OFTEN]
    # WT saves only the crashes up to the message.
    assert len(event_rows(db_engine)) == 2 * 6


async def test_four_crashes_a_day_give_no_message(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_container(db_engine)

    assert await crash_and_restart(new_monitor(db_engine), clock, 12, 6 * 60) == []


async def test_a_wt_restart_keeps_the_crash_count(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_container(db_engine)
    await crash_and_restart(new_monitor(db_engine), clock, 3, 60)

    assert await crash_and_restart(new_monitor(db_engine), clock, 2, 60) == [OFTEN]


async def test_the_crash_alert_switch_also_stops_the_count(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_container(db_engine)
    monitor = new_monitor(db_engine, Settings(crash_alert=False))

    assert await crash_and_restart(monitor, clock, 6, 60) == []
    assert event_rows(db_engine) == []


async def test_a_crash_of_a_container_with_no_row_is_not_counted(
    db_engine: Engine, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The row goes between the two reads.
    async def on(self: HealthMonitor, name: str) -> bool:
        return True

    monkeypatch.setattr(HealthMonitor, "_crash_alert_on", on)

    assert await crash_and_restart(new_monitor(db_engine), clock, 6, 60) == []


async def test_a_crash_that_wt_cannot_save_is_logged(
    db_engine: Engine,
    clock: FakeClock,
    request: pytest.FixtureRequest,
    caplog: pytest.LogCaptureFixture,
) -> None:
    add_container(db_engine)
    request.getfixturevalue("full_disk")

    assert await crash_and_restart(new_monitor(db_engine), clock, 5, 60) == []
    assert "Cannot save the crash of web" in caplog.text


# Certificates that end soon.


async def https_monitor(
    engine: Engine, clock: FakeClock, *names: str
) -> tuple[HealthMonitor, FakeProbe]:
    """A monitor with these running containers, each with its own URL."""
    for name in names:
        set_url(engine, f"https://{name}.example.com/", name)
    fake = FakeProbe(clock)
    monitor = HealthMonitor(
        engine, Settings(uptime_interval_minutes=30), on_change=Changes(), probe=fake
    )
    sync_with(monitor, **dict.fromkeys(names, "running"))
    return monitor, fake


async def test_a_certificate_that_ends_soon_gives_one_message(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor, fake = await https_monitor(db_engine, clock, "git", "web")
    fake.cert_end = clock.now() + timedelta(days=15)
    assert await ticks(monitor, clock, 60) == []

    clock.advance(timedelta(days=1).total_seconds())
    day = fake.cert_end.date().isoformat()

    # The 2 apps use the same certificate.
    assert await ticks(monitor, clock, 60) == [
        ("git, web", EventKind.CERT_ENDS, cert_detail(fake.cert_end.date()))
    ]
    with Session(db_engine) as session:
        assert [row.detail for row in session.exec(select(Event))] == [day, day]
    clock.advance(timedelta(days=5).total_seconds())
    assert await ticks(monitor, clock, 60) == []


async def test_a_wt_restart_does_not_send_the_certificate_message_again(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor, fake = await https_monitor(db_engine, clock, "web")
    fake.cert_end = clock.now() + timedelta(days=10)
    assert len(await ticks(monitor, clock, 5)) == 1

    after, fake_after = await https_monitor(db_engine, clock, "web")
    fake_after.cert_end = fake.cert_end
    assert await ticks(after, clock, 60) == []

    # The next certificate.
    fake_after.cert_end = clock.now() + timedelta(days=90)
    assert await ticks(after, clock, 60) == []
    clock.advance(timedelta(days=80).total_seconds())
    assert len(await ticks(after, clock, 60)) == 1


async def test_check_now_also_finds_a_certificate_that_ends_soon(
    db_engine: Engine, clock: FakeClock
) -> None:
    monitor, fake = await https_monitor(db_engine, clock, "web")
    fake.cert_end = clock.now() + timedelta(days=3)

    await monitor.check_now("web")

    assert [change[:2] for change in queued(monitor)] == [("web", EventKind.CERT_ENDS)]


async def test_a_certificate_event_that_wt_cannot_save_gives_no_message(
    db_engine: Engine,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # With no saved event, WT would send the message at each check.
    def full(*_: object) -> None:
        raise OperationalError("INSERT", {}, Exception("disk is full"))

    monkeypatch.setattr("wt.health.monitor._save_cert_ends", full)
    monitor, fake = await https_monitor(db_engine, clock, "web")
    fake.cert_end = clock.now() + timedelta(days=3)

    assert await ticks(monitor, clock, 5) == []
    assert "Cannot save the end of a certificate" in caplog.text

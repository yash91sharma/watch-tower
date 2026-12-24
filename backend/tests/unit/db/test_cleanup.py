"""Tests for wt.db.cleanup."""

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

from wt.clock import FakeClock
from wt.db import LOCAL_HOST_ID, cleanup
from wt.db.models import (
    AlertKind,
    AlertTrigger,
    AuthSession,
    Container,
    ErrorSource,
    ErrorType,
    ErrorTypeCount,
    Event,
    EventKind,
    LogSample,
    MetricTier,
    Notification,
    NotificationKind,
    NotificationPriority,
    ResourceAlert,
    Severity,
)


def add_rows(engine: Engine, clock: FakeClock) -> None:
    now = clock.now()
    with Session(engine) as session:
        container = Container(host_id=LOCAL_HOST_ID, name="app")
        session.add(container)
        session.commit()
        assert container.id is not None
        for days in (31, 29):
            session.add(
                Event(
                    container_id=container.id,
                    kind=EventKind.RESTART_LOOP,
                    time=now - timedelta(days=days),
                )
            )
        for name, expires in (
            ("expired", now - timedelta(seconds=1)),
            ("valid", now + timedelta(days=1)),
        ):
            session.add(
                AuthSession(
                    token_hash=name,
                    browser_hash="browser-hash",
                    created=now - timedelta(days=30),
                    expires=expires,
                    last_seen=now,
                    verified_at=now - timedelta(days=30),
                )
            )
        # Active old alert stays; resolved old alert (> 30 d) goes; recent resolved stays.
        session.add(
            ResourceAlert(
                host_id=LOCAL_HOST_ID,
                alert_key="vm:cpu",
                kind=AlertKind.VM_CPU,
                severity=Severity.NORMAL,
                trigger=AlertTrigger.ANOMALY,
                title="Active",
                message="Still active",
                detail="detail",
                started_at=now - timedelta(days=40),
                resolved_at=None,
            )
        )
        for key, resolved_days in (("old_resolved", 31), ("recent_resolved", 10)):
            session.add(
                ResourceAlert(
                    host_id=LOCAL_HOST_ID,
                    alert_key=key,
                    kind=AlertKind.VM_DISK,
                    severity=Severity.CRITICAL,
                    trigger=AlertTrigger.THRESHOLD,
                    title=key,
                    message=key,
                    detail="detail",
                    started_at=now - timedelta(days=resolved_days + 1),
                    resolved_at=now - timedelta(days=resolved_days),
                )
            )
        for title, age_days in (("old_notif", 31), ("recent_notif", 5)):
            session.add(
                Notification(
                    kind=NotificationKind.ALERT,
                    priority=NotificationPriority.DEFAULT,
                    title=title,
                    body="body",
                    path="/",
                    created_at=now - timedelta(days=age_days),
                )
            )
        session.commit()


def test_old_events_and_expired_sessions_go(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_rows(db_engine, clock)

    cleanup.delete_old_rows(db_engine)

    with Session(db_engine) as session:
        event_ages = [clock.now() - event.time for event in session.exec(select(Event))]
        sessions = [row.token_hash for row in session.exec(select(AuthSession))]
        alerts = sorted(row.alert_key for row in session.exec(select(ResourceAlert)))
        notifs = [row.title for row in session.exec(select(Notification))]
    assert event_ages == [timedelta(days=29)]
    assert sessions == ["valid"]
    assert alerts == ["recent_resolved", "vm:cpu"]
    assert notifs == ["recent_notif"]


def test_old_log_rows_and_error_types_go(db_engine: Engine, clock: FakeClock) -> None:
    now = clock.now()
    hour, day = timedelta(hours=1), timedelta(days=1)
    with Session(db_engine) as session:
        container = Container(host_id=LOCAL_HOST_ID, name="app")
        session.add(container)
        session.commit()
        assert container.id is not None
        for tier, age in (
            (MetricTier.MINUTE, 25 * hour),
            (MetricTier.MINUTE, 23 * hour),
            (MetricTier.QUARTER, 8 * day),
            (MetricTier.QUARTER, 6 * day),
            (MetricTier.HOUR, 31 * day),
            (MetricTier.HOUR, 29 * day),
        ):
            session.add(LogSample(container_id=container.id, tier=tier, time=now - age))
        types = {
            key: ErrorType(
                container_id=container.id,
                source=ErrorSource.LOG,
                key=key,
                text=key,
                first_seen=now - 10 * day,
                last_seen=now - age,
            )
            for key, age in (("old", 8 * day), ("new", hour))
        }
        session.add_all(types.values())
        session.commit()
        for error_type, age, count in (
            (types["new"], 8 * day, 3),
            (types["new"], hour, 2),
            (types["old"], 8 * day, 1),
        ):
            assert error_type.id is not None
            session.add(
                ErrorTypeCount(error_type_id=error_type.id, time=now - age, count=count)
            )
        session.commit()

    cleanup.delete_old_rows(db_engine)

    with Session(db_engine) as session:
        samples = {
            (row.tier, now - row.time) for row in session.exec(select(LogSample))
        }
        keys = [row.key for row in session.exec(select(ErrorType))]
        counts = [row.count for row in session.exec(select(ErrorTypeCount))]
    assert samples == {
        (MetricTier.MINUTE, 23 * hour),
        (MetricTier.QUARTER, 6 * day),
        (MetricTier.HOUR, 29 * day),
    }
    assert keys == ["new"]
    assert counts == [2]


@pytest.mark.anyio
async def test_worker_runs_at_start_and_each_hour(
    db_engine: Engine, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    start = clock.now()
    run_times: list[timedelta] = []
    two_runs = asyncio.Event()
    loop = asyncio.get_running_loop()

    # The worker calls this in a thread.
    def fake_delete(engine: Engine) -> None:
        run_times.append(clock.now() - start)
        if len(run_times) == 2:
            loop.call_soon_threadsafe(two_runs.set)

    monkeypatch.setattr(cleanup, "delete_old_rows", fake_delete)

    task = asyncio.create_task(cleanup.run(db_engine))
    await two_runs.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert run_times[:2] == [timedelta(0), timedelta(hours=1)]

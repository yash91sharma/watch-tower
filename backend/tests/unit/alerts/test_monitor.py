"""Unit/integration tests for wt.alerts.monitor."""

import asyncio
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import respx
from fakes.push.crypto import make_subscriber
from sqlalchemy import Engine
from sqlmodel import Session, col, select

from tests.factories import make_info
from tests.fake_docker import FakeDocker
from wt.alerts.monitor import AlertMonitor, run_alerts
from wt.alerts.store import active_alerts
from wt.bus import Bus, Topic
from wt.clock import FakeClock
from wt.config import Env, Settings, save_settings
from wt.db import LOCAL_HOST_ID, find_container
from wt.db.models import (
    AlertKind,
    AlertTrigger,
    ContainerSample,
    MetricTier,
    Notification,
    NotificationKind,
    NotificationPriority,
    ResourceAlert,
    Severity,
    VmSample,
)
from wt.docker.inventory import Inventory
from wt.docker.logs import LogLine
from wt.notify.push import save_subscription
from wt.notify.queue import PushQueue

pytestmark = pytest.mark.anyio

PUSH_URL = "http://push.test:8000"
ENDPOINT = f"{PUSH_URL}/sub/1"
ENV = Env(data_dir=Path("."), push_test_url=PUSH_URL)
GIB = 1024**3


def add_vm_samples(
    engine: Engine,
    clock: FakeClock,
    count: int,
    *,
    cpu: float = 10.0,
    mem_used: int = 2 * GIB,
    mem_total: int = 8 * GIB,
    load_5: float = 0.4,
    disk_used: int = 20 * GIB,
    disk_total: int = 100 * GIB,
    swap_used: int = 0,
    swap_total: int = 0,
) -> None:
    now = clock.now().replace(second=0, microsecond=0)
    with Session(engine) as session:
        for i in range(count):
            t = now - timedelta(minutes=count - i)
            session.merge(
                VmSample(
                    host_id=LOCAL_HOST_ID,
                    tier=MetricTier.MINUTE,
                    time=t,
                    cpu_percent=cpu,
                    mem_used=mem_used,
                    mem_total=mem_total,
                    swap_used=swap_used,
                    swap_total=swap_total,
                    load_1=load_5,
                    load_5=load_5,
                    load_15=load_5,
                    disk_used=disk_used,
                    disk_total=disk_total,
                    disk_read_bps=0.0,
                    disk_write_bps=0.0,
                    net_rx_bps=0.0,
                    net_tx_bps=0.0,
                )
            )
        session.commit()


def add_container_samples(
    engine: Engine,
    clock: FakeClock,
    name: str,
    count: int,
    *,
    cpu: float = 5.0,
    mem_used: int = 200 * 1024 * 1024,
    mem_limit: int = 8 * GIB,
) -> None:
    now = clock.now().replace(second=0, microsecond=0)
    with Session(engine) as session:
        row = find_container(session, name)
        assert row is not None
        assert row.id is not None
        for i in range(count):
            t = now - timedelta(minutes=count - i)
            session.merge(
                ContainerSample(
                    container_id=row.id,
                    tier=MetricTier.MINUTE,
                    time=t,
                    cpu_percent=cpu,
                    mem_used=mem_used,
                    mem_limit=mem_limit,
                    net_rx_bps=0.0,
                    net_tx_bps=0.0,
                    disk_read_bps=0.0,
                    disk_write_bps=0.0,
                )
            )
        session.commit()


async def test_monitor_opens_notifies_deduplicates_resolves_and_respects_cooldown(
    db_engine: Engine, clock: FakeClock
) -> None:
    bus = Bus()
    inventory = Inventory(db_engine)
    fake_docker = FakeDocker()
    fake_docker.add(make_info("immich_ml", "immich:1.0", project="immich"))
    fake_docker.add(make_info("idle_app", "nginx:1.0", project="web"))
    fake_docker.log_lines["immich_ml"] = [
        LogLine(clock.now(), "stderr", "processing faces")
    ]
    await inventory.sync_all(fake_docker)

    _, pub, auth = make_subscriber()
    save_subscription(db_engine, ENDPOINT, pub, auth, "Pixel", None)

    monitor = AlertMonitor(
        db_engine,
        ENV,
        PushQueue(db_engine, ENV),
        inventory,
        bus,
        lambda: fake_docker,
        Settings(alert_preset="medium"),
    )

    # Empty DB -> no-op.
    await monitor.evaluate(cores=8)

    # 5 minutes of 90% VM CPU caused by immich_ml (80% = 6.4 cores -> also triggers container CPU).
    add_vm_samples(db_engine, clock, 5, cpu=90.0)
    add_container_samples(db_engine, clock, "immich_ml", 10, cpu=80.0)
    # idle_app has no samples yet (tests empty-samples skip branch).

    with respx.mock, bus.subscribe([Topic.NOTIFICATION]) as sub:
        route = respx.post(ENDPOINT).mock(return_value=httpx.Response(201))
        await monitor.evaluate(cores=8)
        msg = await asyncio.wait_for(sub.get(), timeout=1)
        assert msg.topic is Topic.NOTIFICATION

    # Deduplicated: only vm:cpu opened, not container:cpu:immich_ml.
    assert route.call_count == 1
    with Session(db_engine) as session:
        alerts = active_alerts(session)
        notifs = list(session.exec(select(Notification)).all())
    assert len(alerts) == 1
    assert alerts[0].alert_key == "vm:cpu"
    assert alerts[0].container_name == "immich_ml"
    assert alerts[0].notified_at is not None
    assert len(notifs) == 1
    assert notifs[0].kind is NotificationKind.ALERT

    # Second evaluate while still high -> no duplicate alert or push.
    with respx.mock:
        await monitor.evaluate(cores=8)
    with Session(db_engine) as session:
        assert len(active_alerts(session)) == 1

    # Recover silently (3 minutes at 20% CPU) -> no push notification!
    clock.advance(timedelta(minutes=5).total_seconds())
    add_vm_samples(db_engine, clock, 3, cpu=20.0)
    add_container_samples(db_engine, clock, "immich_ml", 3, cpu=5.0)
    with respx.mock, bus.subscribe([Topic.NOTIFICATION]) as sub:
        await monitor.evaluate(cores=8)
        msg = await asyncio.wait_for(sub.get(), timeout=1)
        assert msg.topic is Topic.NOTIFICATION
    with Session(db_engine) as session:
        assert active_alerts(session) == []
        all_alerts = list(session.exec(select(ResourceAlert)).all())
        assert all_alerts[0].resolved_at is not None

    # Spike again within 15-minute threshold cooldown -> suppressed.
    clock.advance(timedelta(minutes=6).total_seconds())
    add_vm_samples(db_engine, clock, 5, cpu=92.0)
    add_container_samples(db_engine, clock, "immich_ml", 5, cpu=5.0)
    with respx.mock:
        await monitor.evaluate(cores=8)
    with Session(db_engine) as session:
        assert active_alerts(session) == []


async def test_monitor_off_preset_resolves_active_alerts_silently(
    db_engine: Engine, clock: FakeClock
) -> None:
    bus = Bus()
    inventory = Inventory(db_engine)
    fake_docker = FakeDocker()
    fake_docker.add(make_info("wt", "wt:1.0", project="wt"))
    await inventory.sync_all(fake_docker)

    monitor = AlertMonitor(
        db_engine,
        ENV,
        PushQueue(db_engine, ENV),
        inventory,
        bus,
        lambda: fake_docker,
        Settings(),
    )
    # Trigger container memory alert (explicit mem_limit < vm mem_total) + disk alert.
    add_vm_samples(db_engine, clock, 3, disk_used=90 * GIB, disk_total=100 * GIB)
    add_container_samples(
        db_engine,
        clock,
        "wt",
        3,
        mem_used=320 * 1024 * 1024,
        mem_limit=364 * 1024 * 1024,
    )
    # No push subscriptions -> still records active alert and in-app notification!
    await monitor.evaluate(cores=4)
    with Session(db_engine) as session:
        keys = {a.alert_key for a in active_alerts(session)}
    assert keys == {"vm:disk", "container:memory:wt"}

    # Switching preset to off via worker resolves all active alerts silently.
    task = asyncio.create_task(run_alerts(monitor, db_engine, bus))
    await clock.sleep(0)
    try:
        save_settings(db_engine, Settings(alert_preset="off"))
        with bus.subscribe([Topic.NOTIFICATION]) as sub:
            bus.publish(Topic.SETTINGS)
            await asyncio.wait_for(sub.get(), timeout=1)
        assert monitor.settings.alert_preset == "off"
        # Calling apply_settings(off) again when nothing active is a no-op.
        await monitor.apply_settings(Settings(alert_preset="off"))
        # Evaluating while off is a no-op.
        await monitor.evaluate(cores=4)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    with Session(db_engine) as session:
        assert active_alerts(session) == []


async def test_monitor_swap_stopped_container_and_multiple_resolved_rows(
    db_engine: Engine, clock: FakeClock
) -> None:
    bus = Bus()
    inventory = Inventory(db_engine)
    fake_docker = FakeDocker()
    fake_docker.add(make_info("stopped_app", "nginx:1.0", state="exited"))
    await inventory.sync_all(fake_docker)

    monitor = AlertMonitor(
        db_engine,
        ENV,
        PushQueue(db_engine, ENV),
        inventory,
        bus,
        lambda: fake_docker,
        Settings(),
    )
    # 3 resolved alerts (20m, 10m, 15m ago) to test newest timestamp tracking.
    now = clock.now()
    with Session(db_engine) as session:
        for mins_ago in (20, 10, 15):
            session.add(
                ResourceAlert(
                    host_id=LOCAL_HOST_ID,
                    alert_key="vm:swap",
                    kind=AlertKind.VM_SWAP,
                    severity=Severity.NORMAL,
                    trigger=AlertTrigger.THRESHOLD,
                    title="old",
                    message="old",
                    detail="old",
                    started_at=now - timedelta(minutes=mins_ago + 5),
                    resolved_at=now - timedelta(minutes=mins_ago),
                )
            )
        session.commit()
    add_vm_samples(db_engine, clock, 5, swap_used=70 * GIB, swap_total=100 * GIB)
    await monitor.evaluate(cores=4)
    with Session(db_engine) as session:
        # Suppressed because newest resolved was 10 min ago (< 15 min threshold cooldown).
        assert active_alerts(session) == []

    # Switching back to medium while nothing active does not publish.
    await monitor.apply_settings(Settings(alert_preset="medium"))


async def test_monitor_runs_llm_triage_with_container_logs(
    db_engine: Engine, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import socket

    def resolve(
        host: str, port: object, *args: object, **kwargs: object
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("172.18.0.4", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    bus = Bus()
    inventory = Inventory(db_engine)
    fake_docker = FakeDocker()
    fake_docker.add(make_info("immich_ml", "immich:1.0", project="immich"))
    fake_docker.log_lines["immich_ml"] = [
        LogLine(clock.now(), "stderr", "running clip inference")
    ]
    await inventory.sync_all(fake_docker)

    monitor = AlertMonitor(
        db_engine,
        ENV,
        PushQueue(db_engine, ENV),
        inventory,
        bus,
        lambda: fake_docker,
        Settings(
            alert_preset="medium",
            llm_url="http://llm.example.com:11434",
            llm_model="qwen3:4b",
        ),
    )
    add_vm_samples(db_engine, clock, 5, cpu=90.0)
    add_container_samples(db_engine, clock, "immich_ml", 5, cpu=75.0)
    reply = httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "summary": "immich uses much CPU.",
                                "lines": ["immich_ml uses 75% CPU for clip inference."],
                            }
                        )
                    }
                }
            ]
        },
    )
    with respx.mock:
        respx.post("http://llm.example.com:11434/v1/chat/completions").mock(
            return_value=reply
        )
        await monitor.evaluate(cores=8)
    with Session(db_engine) as session:
        alerts = active_alerts(session)
    assert len(alerts) == 1
    assert alerts[0].llm_used is True
    assert alerts[0].message == "immich_ml uses 75% CPU for clip inference."
    with Session(db_engine) as session:
        [note] = session.exec(select(Notification)).all()
    assert note.body == "immich_ml uses 75% CPU for clip inference."


async def test_a_full_disk_gives_a_message_at_each_level(
    db_engine: Engine, clock: FakeClock
) -> None:
    inventory = Inventory(db_engine)
    fake_docker = FakeDocker()
    fake_docker.add(make_info("wt", "wt:1.0", project="wt"))
    await inventory.sync_all(fake_docker)
    monitor = AlertMonitor(
        db_engine,
        ENV,
        PushQueue(db_engine, ENV),
        inventory,
        Bus(),
        lambda: fake_docker,
        Settings(),
    )
    started = clock.now()

    for percent in (84, 86, 88, 91, 93, 89, 92, 95, 99):
        clock.advance(60)
        add_vm_samples(db_engine, clock, 1, disk_used=percent * GIB)
        await monitor.evaluate(cores=8)

    with Session(db_engine) as session:
        messages = session.exec(select(Notification).order_by(col(Notification.id)))
        sent = [(item.body.split(".")[0], item.priority) for item in messages]
        alerts = session.exec(select(ResourceAlert)).all()
    assert sent == [
        ("VM disk is 86% full", NotificationPriority.DEFAULT),
        ("VM disk is 91% full", NotificationPriority.HIGH),
        ("VM disk is 95% full", NotificationPriority.HIGH),
    ]
    # One alert: the newest text, and the time of the first one.
    assert [(row.severity, row.detail) for row in alerts] == [
        (Severity.CRITICAL, "VM disk is 95% full (limit 85%).")
    ]
    assert alerts[0].resolved_at is None
    assert alerts[0].started_at == started + timedelta(minutes=2)

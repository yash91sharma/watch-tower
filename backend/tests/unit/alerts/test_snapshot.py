"""Output test for the alert snapshot (wt.alerts.monitor._load_snapshot)."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import Engine
from sqlmodel import Session

from tests.factories import make_info
from tests.fake_docker import FakeDocker
from wt.alerts.attribute import ContainerMetricsWindow
from wt.alerts.detect import VmPoint, eval_vm_disk
from wt.alerts.monitor import _load_snapshot  # pyright: ignore[reportPrivateUsage]
from wt.alerts.presets import PRESET_RULES
from wt.clock import FakeClock
from wt.db import LOCAL_HOST_ID, find_container
from wt.db.models import (
    AlertKind,
    AlertTrigger,
    ContainerSample,
    MetricTier,
    ResourceAlert,
    Severity,
    VmSample,
)
from wt.docker.inventory import Inventory

pytestmark = pytest.mark.anyio

GIB = 1024**3
MIB = 1024**2
CORES = 4
RULES = PRESET_RULES["medium"]


def _vm(time: datetime, step: int) -> VmSample:
    swap = 0 if step == 0 else 4 * GIB
    return VmSample(
        host_id=LOCAL_HOST_ID,
        tier=MetricTier.MINUTE,
        time=time,
        cpu_percent=10.0 * step,
        mem_used=(step + 1) * GIB,
        mem_total=8 * GIB,
        swap_used=swap // 4,
        swap_total=swap,
        load_1=0.0,
        load_5=0.4 * (step + 1),
        load_15=0.0,
        disk_used=20 * GIB,
        disk_total=100 * GIB,
        disk_read_bps=0.0,
        disk_write_bps=0.0,
        net_rx_bps=0.0,
        net_tx_bps=0.0,
    )


def _sample(
    container_id: int, time: datetime, cpu: float, mem_used: int, mem_limit: int
) -> ContainerSample:
    return ContainerSample(
        container_id=container_id,
        tier=MetricTier.MINUTE,
        time=time,
        cpu_percent=cpu,
        mem_used=mem_used,
        mem_limit=mem_limit,
        net_rx_bps=0.0,
        net_tx_bps=0.0,
        disk_read_bps=100.0,
        disk_write_bps=None if cpu > 10 else 50.0,
    )


def _alert(key: str, kind: AlertKind, started: datetime) -> ResourceAlert:
    return ResourceAlert(
        host_id=LOCAL_HOST_ID,
        alert_key=key,
        kind=kind,
        severity=Severity.NORMAL,
        trigger=AlertTrigger.THRESHOLD,
        title="t",
        message="m",
        detail="d",
        started_at=started,
    )


def _container_id(session: Session, name: str) -> int:
    row = find_container(session, name)
    assert row is not None
    assert row.id is not None
    return row.id


async def test_the_snapshot_of_vm_containers_and_alerts(
    db_engine: Engine, clock: FakeClock
) -> None:
    docker = FakeDocker()
    docker.add(make_info("web", project="site"))
    docker.add(make_info("db"))
    docker.add(make_info("idle"))
    docker.add(make_info("off", state="exited"))
    inventory = Inventory(db_engine)
    await inventory.sync_all(docker)
    now = clock.now().replace(second=0, microsecond=0)
    minute = timedelta(minutes=1)
    with Session(db_engine) as session:
        web, db, off = (_container_id(session, n) for n in ("web", "db", "off"))
        for step in range(3):
            session.add(_vm(now - (3 - step) * minute, step))
        # web: 2 old rows (out of the 5-minute alert window), then 3 new rows.
        for minutes_ago, cpu, mem in [
            (70, 1.0, 50),
            (30, 2.0, 100),
            (3, 5.0, 200),
            (2, 10.0, 300),
            (1, 15.0, 400),
        ]:
            session.add(_sample(web, now - minutes_ago * minute, cpu, mem * MIB, GIB))
        session.add(_sample(db, now - minute, 20.0, 500 * MIB, 0))
        session.add(_sample(off, now - minute, 20.0, 500 * MIB, GIB))
        active = _alert("vm:cpu", AlertKind.VM_CPU, now - 5 * minute)
        session.add(active)
        for key, kind, resolved_ago in [
            ("vm:memory", AlertKind.VM_MEMORY, 20),
            ("vm:memory", AlertKind.VM_MEMORY, 10),
            ("vm:memory", AlertKind.VM_MEMORY, 15),
            ("vm:swap", AlertKind.VM_SWAP, 31),
        ]:
            row = _alert(key, kind, now - (resolved_ago + 5) * minute)
            row.resolved_at = now - resolved_ago * minute
            session.add(row)
        session.commit()
        active_id = active.id

    snapshot = _load_snapshot(db_engine, inventory, now, CORES, RULES)

    assert snapshot.vm_points == [
        VmPoint(0.0, 12.5, 0.4 / CORES, 20.0, None),
        VmPoint(10.0, 25.0, 0.4 * 2 / CORES, 20.0, 25.0),
        VmPoint(20.0, 37.5, 0.4 * 3 / CORES, 20.0, 25.0),
    ]
    assert (snapshot.vm_cpu, snapshot.vm_mem_used, snapshot.vm_mem_total) == (
        20.0,
        3 * GIB,
        8 * GIB,
    )
    assert snapshot.vm_mem_percent == 37.5
    assert snapshot.container_cpu_cores == {
        # None: the gaps after the rows of 70 and 30 minutes ago.
        "web": [
            None if cpu is None else cpu / 100 * CORES
            for cpu in (1.0, None, 2.0, None, 5.0, 10.0, 15.0)
        ],
        "db": [20.0 / 100 * CORES],
        "idle": [],
    }
    assert snapshot.container_mem_pct == {
        "web": [
            None if mem is None else mem * MIB / GIB * 100
            for mem in (50, None, 100, None, 200, 300, 400)
        ],
        "db": [None],
        "idle": [],
    }
    assert snapshot.windows == [
        ContainerMetricsWindow(
            name="db",
            app_label="db",
            cpu_percent=20.0,
            cpu_baseline=None,
            mem_bytes=500 * MIB,
            mem_growth_bytes=0,
            disk_io_bps=100.0,
        ),
        ContainerMetricsWindow(
            name="web",
            app_label="site",
            cpu_percent=10.0,
            cpu_baseline=None,
            mem_bytes=400 * MIB,
            mem_growth_bytes=300 * MIB,
            disk_io_bps=(150.0 + 150.0 + 100.0) / 3,
        ),
    ]
    assert [(key, row.id) for key, row in snapshot.active.items()] == [
        ("vm:cpu", active_id)
    ]
    assert snapshot.last_resolved == {"vm:memory": now - 10 * minute}


async def test_a_container_with_only_old_rows_uses_its_last_row(
    db_engine: Engine, clock: FakeClock
) -> None:
    """No row in the alert window or the growth window: the window uses the last row."""
    docker = FakeDocker()
    docker.add(make_info("old"))
    inventory = Inventory(db_engine)
    await inventory.sync_all(docker)
    now = clock.now().replace(second=0, microsecond=0)
    minute = timedelta(minutes=1)
    with Session(db_engine) as session:
        old = _container_id(session, "old")
        session.add(_vm(now - minute, 0))
        session.add(_sample(old, now - 120 * minute, 4.0, 100 * MIB, GIB))
        session.add(_sample(old, now - 90 * minute, 8.0, 300 * MIB, GIB))
        session.commit()

    snapshot = _load_snapshot(db_engine, inventory, now, CORES, RULES)

    assert snapshot.container_cpu_cores == {
        # None: the gap between the rows, and the gap after the last row.
        "old": [4.0 / 100 * CORES, None, 8.0 / 100 * CORES, None]
    }
    assert snapshot.windows == [
        ContainerMetricsWindow(
            name="old",
            app_label="old",
            cpu_percent=8.0,
            cpu_baseline=None,
            mem_bytes=300 * MIB,
            mem_growth_bytes=0,
            disk_io_bps=150.0,
        )
    ]


async def test_a_gap_in_the_rows_is_a_none_in_the_series(
    db_engine: Engine, clock: FakeClock
) -> None:
    """An alert window must not join rows from before and after a stop of WT or of the
    container. One missed minute is not a gap (a 60 s poll can miss a minute).
    """
    docker = FakeDocker()
    docker.add(make_info("web"))
    docker.add(make_info("late"))
    inventory = Inventory(db_engine)
    await inventory.sync_all(docker)
    now = clock.now().replace(second=0, microsecond=0)
    minute = timedelta(minutes=1)
    with Session(db_engine) as session:
        web, late = (_container_id(session, n) for n in ("web", "late"))
        # VM: WT did not run from 7 to 4 minutes ago. Then it missed one minute.
        for minutes_ago in (9, 8, 3, 1):
            session.add(_vm(now - minutes_ago * minute, 1))
        for minutes_ago in (9, 8, 3, 1):
            session.add(_sample(web, now - minutes_ago * minute, 5.0, 100 * MIB, GIB))
        # late: its last row is from before a stop. It runs again, with no row yet.
        session.add(_sample(late, now - 9 * minute, 5.0, 100 * MIB, GIB))
        session.commit()

    snapshot = _load_snapshot(db_engine, inventory, now, CORES, RULES)

    point = VmPoint(10.0, 25.0, 0.8 / CORES, 20.0, 25.0)
    gap = VmPoint(None, None, None, None, None)
    assert snapshot.vm_points == [point, point, gap, point, point]
    cores = 5.0 / 100 * CORES
    assert snapshot.container_cpu_cores == {
        "late": [cores, None],
        "web": [cores, cores, None, cores, cores],
    }
    pct = 100 * MIB / GIB * 100
    assert snapshot.container_mem_pct == {
        "late": [pct, None],
        "web": [pct, pct, None, pct, pct],
    }


async def test_a_last_vm_row_before_the_minute_that_ended_is_a_gap(
    db_engine: Engine, clock: FakeClock
) -> None:
    inventory = Inventory(db_engine)
    now = clock.now().replace(second=0, microsecond=0)
    with Session(db_engine) as session:
        session.add(_vm(now - timedelta(minutes=3), 1))
        session.commit()

    snapshot = _load_snapshot(db_engine, inventory, now, CORES, RULES)

    assert snapshot.vm_points == [
        VmPoint(10.0, 25.0, 0.8 / CORES, 20.0, 25.0),
        VmPoint(None, None, None, None, None),
    ]
    # The disk check has no current value, so it does not open or close an alert.
    disk = eval_vm_disk(snapshot.vm_points, RULES)
    assert (disk.triggered, disk.recovered) == (None, False)

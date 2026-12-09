"""Unit tests for historical metric summarization and container name suggestions."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine
from sqlmodel import Session

from wt.clock import FakeClock
from wt.db import LOCAL_HOST_ID
from wt.db.models import Container, ContainerSample, MetricTier, VmSample
from wt.mcp.summarize import (
    suggest_containers,
    summarize_container_range,
    summarize_series,
    summarize_vm_range,
)


def test_summarize_series_handles_empty_nulls_and_percentiles() -> None:
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    assert summarize_series([]) is None
    assert summarize_series([(t0, None)]) is None

    points = [
        (t0 + timedelta(minutes=i), float(val) if val is not None else None)
        for i, val in enumerate([10, None, 20, 30, 80, 40])
    ]
    stats = summarize_series(points)
    assert stats is not None
    assert stats.min == 10.0
    assert stats.avg == 36.0
    assert stats.max == 80.0
    assert stats.p95 == 80.0
    assert stats.latest == 40.0
    assert stats.sample_count == 5
    assert stats.peak_time == (t0 + timedelta(minutes=4)).isoformat()


def test_summarize_vm_and_container_ranges(db_engine: Engine, clock: FakeClock) -> None:
    now = clock.now()
    with Session(db_engine) as session:
        empty_vm = summarize_vm_range(session, "1h")
        assert empty_vm["sample_count"] == 0
        assert empty_vm["summary"] is None

        app = Container(
            host_id=LOCAL_HOST_ID,
            name="immich-server",
            compose_project="immich",
            enabled=True,
        )
        excluded = Container(
            host_id=LOCAL_HOST_ID,
            name="hidden-app",
            compose_project="hidden",
            enabled=False,
        )
        session.add(app)
        session.add(excluded)
        session.commit()
        session.refresh(app)
        session.refresh(excluded)
        assert app.id is not None
        assert excluded.id is not None

        empty_c = summarize_container_range(session, app.id, app.name, "1h")
        assert empty_c["sample_count"] == 0

        for idx, (cpu, mem, swap) in enumerate(
            [(20.0, 2_000_000_000, 0), (50.0, 4_000_000_000, 100_000_000)]
        ):
            ts = now - timedelta(minutes=20 - idx * 5)
            session.add(
                VmSample(
                    host_id=LOCAL_HOST_ID,
                    tier=MetricTier.MINUTE,
                    time=ts,
                    cpu_percent=cpu,
                    mem_used=mem,
                    mem_total=8_000_000_000,
                    swap_used=swap,
                    swap_total=1_000_000_000,
                    load_1=0.5,
                    load_5=1.2 + idx,
                    load_15=0.8,
                    disk_used=20_000_000_000,
                    disk_total=100_000_000_000,
                    disk_read_bps=1000.0,
                    disk_write_bps=2000.0,
                    net_rx_bps=500.0,
                    net_tx_bps=1500.0,
                )
            )
            session.add(
                ContainerSample(
                    container_id=app.id,
                    tier=MetricTier.MINUTE,
                    time=ts,
                    cpu_percent=cpu / 2,
                    mem_used=mem // 2,
                    mem_limit=8_000_000_000,
                    net_rx_bps=500.0,
                    net_tx_bps=1500.0,
                    disk_read_bps=1000.0,
                    disk_write_bps=2000.0,
                )
            )
            session.add(
                ContainerSample(
                    container_id=excluded.id,
                    tier=MetricTier.MINUTE,
                    time=ts,
                    cpu_percent=90.0,
                    mem_used=1_000_000_000,
                    mem_limit=8_000_000_000,
                    net_rx_bps=0.0,
                    net_tx_bps=0.0,
                    disk_read_bps=0.0,
                    disk_write_bps=0.0,
                )
            )
        session.commit()

        vm_summary = summarize_vm_range(session, "1h")
        assert vm_summary["sample_count"] == 2
        assert vm_summary["summary"]["cpu_percent"]["max"] == 50.0
        assert vm_summary["summary"]["memory_percent"]["max"] == 50.0
        assert vm_summary["summary"]["swap_percent"]["max"] == 10.0
        assert [a["app"] for a in vm_summary["top_apps_by_cpu"]] == ["immich"]

        c_summary = summarize_container_range(session, app.id, app.name, "1h")
        assert c_summary["sample_count"] == 2
        assert c_summary["summary"]["cpu_percent"]["max"] == 25.0


def test_suggest_containers_handles_substring_and_typos() -> None:
    names = [
        "nginx-proxy",
        "immich-server",
        "immich-ml",
        "immich-db",
        "immich-redis",
        "postgres",
    ]
    assert suggest_containers("", names) == []
    assert suggest_containers("immich", names, limit=3) == [
        "immich-db",
        "immich-ml",
        "immich-redis",
    ]
    assert suggest_containers("ngnx-proxy", names) == ["nginx-proxy"]
    assert suggest_containers(
        "immic", ["immic", "immich1", "immich2", "immich3"], limit=2
    ) == [
        "immic",
        "immich1",
    ]
    mixed = suggest_containers("nginx", ["nginx-a", "ngin-1", "ngin-2"], limit=2)
    assert len(mixed) == 2
    assert mixed[0] == "nginx-a"
    assert suggest_containers("zzzzzz", names) == []


def test_summarize_vm_with_no_containers_and_null_metrics(
    db_engine: Engine, clock: FakeClock
) -> None:
    now = clock.now()
    with Session(db_engine) as session:
        session.add(
            VmSample(
                host_id=LOCAL_HOST_ID,
                tier=MetricTier.MINUTE,
                time=now - timedelta(minutes=5),
                cpu_percent=None,
                mem_used=0,
                mem_total=0,
                swap_used=0,
                swap_total=0,
                load_1=0.0,
                load_5=0.0,
                load_15=0.0,
                disk_used=0,
                disk_total=0,
                disk_read_bps=None,
                disk_write_bps=None,
                net_rx_bps=None,
                net_tx_bps=None,
            )
        )
        session.commit()
        vm_summary = summarize_vm_range(session, "1h")
        assert vm_summary["sample_count"] == 1
        assert vm_summary["summary"]["disk_io_avg"] == "-"
        assert vm_summary["summary"]["network_avg"] == "-"
        assert vm_summary["top_apps_by_cpu"] == []

        c = Container(
            host_id=LOCAL_HOST_ID,
            name="idle",
            compose_project=None,
            enabled=True,
        )
        session.add(c)
        session.commit()
        session.refresh(c)
        assert c.id is not None
        session.add(
            ContainerSample(
                container_id=c.id,
                tier=MetricTier.MINUTE,
                time=now - timedelta(minutes=5),
                cpu_percent=None,
                mem_used=1024,
                mem_limit=0,
                net_rx_bps=None,
                net_tx_bps=None,
                disk_read_bps=None,
                disk_write_bps=None,
            )
        )
        session.commit()
        vm_with_idle = summarize_vm_range(session, "1h")
        assert vm_with_idle["top_apps_by_cpu"] == []
        assert vm_with_idle["top_apps_by_memory"][0]["app"] == "idle"
        c_summary = summarize_container_range(session, c.id, c.name, "1h")
        assert c_summary["summary"]["memory_limit"] == "-"

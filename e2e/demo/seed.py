"""Demo history for the README screenshots: 30 days of metrics and some notifications.

run.sh runs it in the demo WT container after WT found the demo containers:
    docker exec -i wt_test_demo_wt python - < seed.py
It uses the WT models and upsert, so the rows are the same as the rows of the sampler.
The values follow the demo containers of apps.sh (CPU limit and memory), with a day cycle.
The newest minutes come from the live sampler.
"""

import math
import os
import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from sqlmodel import Session, select

from wt import clock
from wt.db import LOCAL_HOST_ID, open_db
from wt.db.models import (
    Container,
    ContainerSample,
    EventKind,
    MetricTier,
    Notification,
    NotificationKind,
    NotificationPriority,
    VmSample,
)
from wt.metrics.store import upsert_samples
from wt.notify.messages import health_message

MB = 1024 * 1024
KB = 1024
CORES = os.cpu_count() or 1


@dataclass(frozen=True)
class Demo:
    """A demo container: CPU (cores, the --cpus limit), memory (MB), net and disk (KB/s)."""

    cores: float
    mem_mb: int
    net_rx: float = 1
    net_tx: float = 1
    disk_read: float = 0
    disk_write: float = 1
    # Hours (UTC) with 3 times the CPU and the disk I/O (a night job).
    busy_hours: tuple[int, ...] = ()
    # True: it ran only in the busy hours (the backup job).
    job: bool = False


DEMOS = {
    "photos-server": Demo(0.12, 270, net_rx=40, net_tx=180, disk_read=5, disk_write=20),
    "photos-ml": Demo(0.25, 390, disk_read=30, disk_write=10, busy_hours=(1, 2)),
    "photos-db": Demo(0.04, 130, net_rx=8, net_tx=8, disk_read=60, disk_write=120),
    "photos-redis": Demo(0.003, 28, net_rx=3, net_tx=3),
    "media-server": Demo(0.08, 230, net_rx=30, net_tx=900, disk_read=200),
    "media-requests": Demo(0.003, 95, net_rx=2, net_tx=4),
    "home-hub": Demo(0.05, 190, net_rx=5, net_tx=5, disk_write=8),
    "mqtt": Demo(0.002, 14),
    "docs-app": Demo(0.003, 165, net_rx=2, net_tx=6, disk_write=2),
    "docs-worker": Demo(0.003, 75, disk_read=3, disk_write=5),
    "dns": Demo(0.003, 33, net_rx=4, net_tx=4),
    "backup": Demo(
        0.15, 60, disk_read=20_000, disk_write=500, busy_hours=(3,), job=True
    ),
}

# Fixed demo noise, not for security.
rng = random.Random(7)  # noqa: S311


def day(time: datetime, peak_hour: float = 19, depth: float = 0.35) -> float:
    """A day cycle around 1: the highest at peak_hour (UTC)."""
    hour = time.hour + time.minute / 60
    return 1 + depth * math.cos(2 * math.pi * (hour - peak_hour) / 24)


def noise(size: float) -> float:
    return 1 + rng.uniform(-size, size)


def container_row(
    demo: Demo, container_id: int, tier: MetricTier, time: datetime, mem_limit: int
) -> ContainerSample | None:
    busy = time.hour in demo.busy_hours
    if demo.job and not busy:
        return None
    load = day(time) * noise(0.15) * (3 if busy and not demo.job else 1)
    io = day(time, depth=0.5) * noise(0.3) * (3 if busy and not demo.job else 1)
    mem = demo.mem_mb * (1 + 0.05 * math.sin(time.timestamp() / 50_000)) * noise(0.02)
    if busy and not demo.job:
        mem += 150
    return ContainerSample(
        container_id=container_id,
        tier=tier,
        time=time,
        cpu_percent=min(demo.cores * 100 / CORES * load, 100),
        mem_used=int(mem * MB),
        mem_limit=mem_limit,
        net_rx_bps=demo.net_rx * KB * io,
        net_tx_bps=demo.net_tx * KB * day(time, peak_hour=21, depth=0.8) * noise(0.3),
        disk_read_bps=demo.disk_read * KB * io,
        disk_write_bps=demo.disk_write * KB * io,
    )


def vm_row(
    tier: MetricTier, time: datetime, rows: list[ContainerSample], base: dict[str, int]
) -> VmSample:
    """The VM: the sum of the containers, plus the rest of the VM (the dev host now)."""
    cpu = sum(row.cpu_percent or 0 for row in rows) + 3 * day(time) * noise(0.2)
    mem = base["mem_other"] + sum(row.mem_used for row in rows)
    return VmSample(
        host_id=LOCAL_HOST_ID,
        tier=tier,
        time=time,
        cpu_percent=min(cpu, 100),
        mem_used=min(int(mem * noise(0.01)), base["mem_total"]),
        mem_total=base["mem_total"],
        swap_used=base["swap_used"],
        swap_total=base["swap_total"],
        load_1=cpu * CORES / 100 + 0.3 * noise(0.3),
        load_5=cpu * CORES / 100 + 0.3,
        load_15=cpu * CORES / 100 + 0.3,
        disk_used=base["disk_used"],
        disk_total=base["disk_total"],
        disk_read_bps=sum(row.disk_read_bps or 0 for row in rows) + 50 * KB,
        disk_write_bps=sum(row.disk_write_bps or 0 for row in rows) + 200 * KB,
        net_rx_bps=sum(row.net_rx_bps or 0 for row in rows),
        net_tx_bps=sum(row.net_tx_bps or 0 for row in rows),
    )


def vm_base(live_mem: int) -> dict[str, int]:
    """The VM totals now (from /proc and the data volume), so the history meets the live values."""
    info = {
        line.split(":")[0]: int(line.split()[1]) * KB
        for line in Path("/proc/meminfo").read_text().splitlines()
    }
    used = info["MemTotal"] - info["MemAvailable"]
    disk = os.statvfs("/data")
    return {
        "mem_total": info["MemTotal"],
        "mem_other": max(used - live_mem, 0),
        "swap_total": info["SwapTotal"],
        "swap_used": info["SwapTotal"] - info["SwapFree"],
        "disk_total": disk.f_blocks * disk.f_frsize,
        "disk_used": (disk.f_blocks - disk.f_bfree) * disk.f_frsize,
    }


def times(span: timedelta, step: timedelta, end: datetime) -> list[datetime]:
    first = end - span
    return [first + step * i for i in range(int(span / step))]


def seed_metrics(session: Session, ids: dict[str, int]) -> None:
    now = clock.now().replace(second=0, microsecond=0)
    base = vm_base(sum(demo.mem_mb * MB for demo in DEMOS.values() if not demo.job))
    plans = [
        # 1-minute rows up to 3 minutes ago: the sampler saves the newer minutes.
        (
            MetricTier.MINUTE,
            timedelta(hours=24),
            timedelta(minutes=1),
            now - timedelta(minutes=3),
        ),
        (
            MetricTier.QUARTER,
            timedelta(days=7),
            timedelta(minutes=15),
            now.replace(minute=now.minute // 15 * 15),
        ),
        (
            MetricTier.HOUR,
            timedelta(days=30),
            timedelta(hours=1),
            now.replace(minute=0),
        ),
    ]
    for tier, span, step, end in plans:
        vm_rows: list[VmSample] = []
        container_rows: list[ContainerSample] = []
        for time in times(span, step, end):
            rows = [
                row
                for name, demo in DEMOS.items()
                if (
                    row := container_row(demo, ids[name], tier, time, base["mem_total"])
                )
                is not None
            ]
            container_rows += rows
            vm_rows.append(vm_row(tier, time, rows, base))
        upsert_samples(session, VmSample, vm_rows)
        for start in range(0, len(container_rows), 2000):
            upsert_samples(
                session, ContainerSample, container_rows[start : start + 2000]
            )
        print(
            f"{tier.value}: {len(vm_rows)} VM rows, {len(container_rows)} container rows"
        )


def seed_notifications(session: Session) -> None:
    now = clock.now()
    crashed = health_message(
        "backup", EventKind.CRASHED, "Exit code 1. It did not start in 5 min."
    )
    unhealthy = health_message("home-hub", EventKind.BECAME_UNHEALTHY)
    items = [
        (
            NotificationKind.HEALTH,
            crashed.title,
            crashed.body,
            crashed.path,
            True,
            6,
            False,
        ),
        (
            NotificationKind.HEALTH,
            unhealthy.title,
            unhealthy.body,
            unhealthy.path,
            True,
            40,
            False,
        ),
        (
            NotificationKind.UPDATE,
            "Update: photos-server 1.8.2 -> 1.9.0",
            "Critical. Fixes a path traversal in the share links (CVE-2026-41822).",
            "/containers/photos-server",
            True,
            180,
            False,
        ),
        (
            NotificationKind.ALERT,
            "photos-ml CPU high",
            "photos-ml uses 3 times its usual CPU (face detection job).",
            "/containers/photos-ml",
            False,
            60 * 22,
            True,
        ),
        (
            NotificationKind.CUSTOM,
            "Nightly sync done",
            "rclone copied 214 files.",
            "/",
            False,
            60 * 26,
            True,
        ),
    ]
    for kind, title, body, path, high, minutes_ago, read in items:
        created = now - timedelta(minutes=minutes_ago)
        session.add(
            Notification(
                kind=kind,
                priority=NotificationPriority.HIGH
                if high
                else NotificationPriority.DEFAULT,
                title=title,
                body=body,
                path=path,
                created_at=created,
                read_at=created + timedelta(minutes=5) if read else None,
            )
        )
    print(f"{len(items)} notifications")


def main() -> None:
    engine = open_db(Path("/data"))
    with Session(engine) as session:
        ids = {
            row.name: row.id
            for row in session.exec(
                select(Container).where(Container.host_id == LOCAL_HOST_ID)
            )
            if row.id is not None
        }
        missing = sorted(set(DEMOS) - set(ids))
        if missing:
            raise SystemExit(
                f"WT has no row for: {', '.join(missing)}. Wait for the Docker sync."
            )
        seed_metrics(session, ids)
        seed_notifications(session)
        session.commit()


main()

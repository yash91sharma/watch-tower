"""Load the inputs of the resource alerts: the 1-minute rows and the alert state.

The VM has 24 h of rows. A container has the rows of the last hour. It has 24 h of rows
only when an alert check needs them (see `_needs_day`).
"""

from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import NamedTuple

from sqlalchemy import Engine
from sqlalchemy import select as sa_select
from sqlmodel import Session, col

from wt.alerts.attribute import ContainerMetricsWindow
from wt.alerts.detect import GAP_POINT, VmPoint, tail_above_cpu_limit
from wt.alerts.presets import PresetRules
from wt.alerts.store import AlertState, load_alert_state
from wt.alerts.traffic import TRAFFIC_KINDS
from wt.db import LOCAL_HOST_ID
from wt.db.models import AlertKind, ContainerSample, MetricTier, VmSample
from wt.db.samples import minute_start, select_samples
from wt.docker.inventory import Inventory
from wt.metrics.calc import cores_used, disk_io_bps, mean, percent

LOOKBACK = timedelta(hours=24)
MEM_GROWTH_WINDOW = timedelta(minutes=60)
# Rows further apart than this have a gap: WT or the container did not run. One missed
# minute is not a gap: a poll at a 60 s interval can miss a minute. In the series, a gap is
# None (GAP_POINT for the VM), so no alert window joins the rows before and after it.
MAX_ROW_GAP = timedelta(minutes=2)
# The resource alerts: the CPU, memory, load, disk and swap alerts.
RESOURCE_KINDS = frozenset(AlertKind) - frozenset(TRAFFIC_KINDS)


@dataclass(frozen=True)
class Snapshot:
    vm_points: list[VmPoint]
    vm_cpu: float | None
    vm_mem_used: int
    vm_mem_total: int
    # The series of each running container, by name.
    container_cpu_cores: dict[str, list[float | None]]
    container_mem_pct: dict[str, list[float | None]]
    windows: list[ContainerMetricsWindow]
    alerts: AlertState


class _Point(NamedTuple):
    """The values of one container row."""

    time: datetime
    cpu_percent: float | None
    mem_used: int
    mem_limit: int
    disk_read_bps: float | None
    disk_write_bps: float | None


@dataclass
class _ContainerSeries:
    """The values of one running container, oldest first."""

    name: str
    app_label: str
    cpu_cores: list[float | None] = field(default_factory=list[float | None])
    mem_percent: list[float | None] = field(default_factory=list[float | None])
    # The full rows of the alert window and the growth window.
    recent: list[_Point] = field(default_factory=list[_Point])
    last: _Point | None = None

    def add_gap_before(self, time: datetime) -> None:
        if self.last is not None and _is_gap(self.last.time, time):
            self.cpu_cores.append(None)
            self.mem_percent.append(None)


def load_snapshot(
    engine: Engine,
    inventory: Inventory,
    now: datetime,
    cores: int,
    rules: PresetRules,
) -> Snapshot:
    """Load the alert inputs at `now`."""
    start = now - LOOKBACK
    window_start = now - timedelta(minutes=rules.trigger_minutes)
    growth_start = now - MEM_GROWTH_WINDOW
    minute = minute_start(now)
    with Session(engine) as session:
        vm_rows = session.exec(
            select_samples(VmSample, MetricTier.MINUTE, start, now).where(
                VmSample.host_id == LOCAL_HOST_ID
            )
        ).all()
        latest_vm = vm_rows[-1] if vm_rows else None
        vm_mem_total = latest_vm.mem_total if latest_vm is not None else 0
        series = {
            container_id: _ContainerSeries(row.name, row.app_label)
            for container_id, row in inventory.running_rows(session).items()
        }
        recent_start = min(window_start, growth_start)

        def read(items: dict[int, _ContainerSeries], from_time: datetime) -> None:
            _read_containers(
                session,
                items,
                from_time,
                now,
                keep_start=recent_start,
                cores=cores,
                vm_mem_total=vm_mem_total,
            )

        read(series, recent_start)
        day = {
            container_id: _ContainerSeries(item.name, item.app_label)
            for container_id, item in series.items()
            if _needs_day(item, rules)
        }
        read(day, start)
        series |= day
        alerts = load_alert_state(session, RESOURCE_KINDS, now)

    for item in series.values():
        item.add_gap_before(minute)
    return Snapshot(
        vm_points=_vm_points(vm_rows, cores, minute),
        vm_cpu=latest_vm.cpu_percent if latest_vm is not None else None,
        vm_mem_used=latest_vm.mem_used if latest_vm is not None else 0,
        vm_mem_total=vm_mem_total,
        container_cpu_cores={item.name: item.cpu_cores for item in series.values()},
        container_mem_pct={item.name: item.mem_percent for item in series.values()},
        windows=[
            _container_window(item, item.last, window_start, growth_start)
            for item in series.values()
            if item.last is not None
        ],
        alerts=alerts,
    )


def _needs_day(item: _ContainerSeries, rules: PresetRules) -> bool:
    """True if the rows of the last hour are not sufficient: the container is above the
    CPU limit (the alert compares it with the day), or it has no rows in the last hour (the
    attribution uses its last row).
    """
    return item.last is None or tail_above_cpu_limit(item.cpu_cores, rules) is not None


def _read_containers(
    session: Session,
    series: dict[int, _ContainerSeries],
    start: datetime,
    end: datetime,
    *,
    keep_start: datetime,
    cores: int,
    vm_mem_total: int,
) -> None:
    """Add the container rows in [start, end) to the series.

    24 h of rows are many (1,440 for each container). So WT reads them one at a time and
    keeps the full row only from `keep_start`, and the last row of each container. The
    order by container first lets SQLite read only the rows of these containers.
    """
    if not series:
        return
    rows = session.connection().execute(
        sa_select(
            col(ContainerSample.container_id),
            col(ContainerSample.time),
            col(ContainerSample.cpu_percent),
            col(ContainerSample.mem_used),
            col(ContainerSample.mem_limit),
            col(ContainerSample.disk_read_bps),
            col(ContainerSample.disk_write_bps),
        )
        .where(
            col(ContainerSample.tier) == MetricTier.MINUTE,
            col(ContainerSample.time) >= start,
            col(ContainerSample.time) < end,
            col(ContainerSample.container_id).in_(series),
        )
        .order_by(col(ContainerSample.container_id), col(ContainerSample.time))
    )
    for container_id, time, cpu, mem_used, mem_limit, disk_read, disk_write in rows:
        point = _Point(time, cpu, mem_used, mem_limit, disk_read, disk_write)
        item = series[container_id]
        item.add_gap_before(point.time)
        item.cpu_cores.append(
            cores_used(point.cpu_percent, cores) if cores > 0 else None
        )
        # A container with no limit of its own has the VM memory as its limit.
        has_limit = 0 < point.mem_limit < vm_mem_total
        item.mem_percent.append(
            percent(point.mem_used, point.mem_limit) if has_limit else None
        )
        if point.time >= keep_start:
            item.recent.append(point)
        item.last = point


def _container_window(
    series: _ContainerSeries,
    last: _Point,
    window_start: datetime,
    growth_start: datetime,
) -> ContainerMetricsWindow:
    """The recent values of a container, for the alert attribution. A window with no rows
    uses the last row.
    """
    window = _rows_from(series.recent, window_start) or [last]
    growth = _rows_from(series.recent, growth_start) or [last]
    io_total = sum(
        disk_io_bps(row.disk_read_bps, row.disk_write_bps) or 0.0 for row in window
    )
    return ContainerMetricsWindow(
        name=series.name,
        app_label=series.app_label,
        cpu_percent=mean(row.cpu_percent for row in window),
        mem_bytes=last.mem_used,
        mem_growth_bytes=max(last.mem_used - growth[0].mem_used, 0),
        disk_io_bps=io_total / len(window),
    )


def _rows_from(rows: Sequence[_Point], start: datetime) -> Sequence[_Point]:
    return rows[bisect_left(rows, start, key=lambda row: row.time) :]


def _vm_points(rows: Sequence[VmSample], cores: int, minute: datetime) -> list[VmPoint]:
    """The VM points, with GAP_POINT for each gap. `minute`: the start of the current
    minute (a last row before the minute that ended is a gap too).
    """
    points: list[VmPoint] = []
    for index, row in enumerate(rows):
        if index > 0 and _is_gap(rows[index - 1].time, row.time):
            points.append(GAP_POINT)
        points.append(_vm_point(row, cores))
    if rows and _is_gap(rows[-1].time, minute):
        points.append(GAP_POINT)
    return points


def _vm_point(row: VmSample, cores: int) -> VmPoint:
    return VmPoint(
        cpu_percent=row.cpu_percent,
        mem_percent=percent(row.mem_used, row.mem_total) or 0.0,
        load_ratio=(row.load_5 / cores) if cores > 0 else None,
        disk_percent=percent(row.disk_used, row.disk_total) or 0.0,
        swap_percent=percent(row.swap_used, row.swap_total),
    )


def _is_gap(earlier: datetime, later: datetime) -> bool:
    return later - earlier > MAX_ROW_GAP

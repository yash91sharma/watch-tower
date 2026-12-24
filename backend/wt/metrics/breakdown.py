"""Per-app resource breakdown (live Top 5 + Other + VM overhead) and stacked history."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from urllib.parse import quote

from pydantic import BaseModel
from sqlalchemy import Row
from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from wt.db import LOCAL_HOST_ID
from wt.db.models import Container, ContainerSample, VmSample
from wt.docker.inventory import LiveGroup
from wt.metrics.calc import cores_used, disk_io_bps
from wt.metrics.history import (
    ChartOut,
    HistoryOut,
    RangeKey,
    SeriesOut,
    TimeSlots,
    Unit,
    build_history,
    load_chart,
    network_chart,
)
from wt.metrics.labels import VM_OVERHEAD_LABEL, bytes_label, cpu_label, rate_label
from wt.metrics.sampler import Sampler
from wt.metrics.store import select_samples

TOP_APPS = 5
OTHER_APPS_LABEL = "Other apps"
LOAD_NOTE = "Load is VM-wide. Check CPU and Disk I/O by app to see what drives load."

SliceKind = Literal["app", "other", "overhead"]


class BreakdownSlice(BaseModel):
    """One bar segment and list item in the live Overview breakdown."""

    key: str
    label: str
    value_label: str
    # Share of total used (0-100) for the proportional segmented bar.
    share_percent: float
    kind: SliceKind
    path: str | None = None


class BreakdownOut(BaseModel):
    """Live per-app breakdown for CPU, Memory and Disk I/O, and the requests and errors
    (server errors and error lines) of the last hour.
    """

    cpu: list[BreakdownSlice]
    memory: list[BreakdownSlice]
    disk_io: list[BreakdownSlice]
    requests: list[BreakdownSlice] = []
    errors: list[BreakdownSlice] = []


@dataclass(frozen=True)
class AppMetric:
    key: str
    label: str
    value: float
    path: str


AppEntry = tuple[str, str, str, list[str]]


def app_entries(groups: Sequence[LiveGroup]) -> list[AppEntry]:
    """The apps: (key, label, path, container names). A Compose project is 1 app. Each
    container with no project is an app.
    """
    return [
        (
            f"app:{group.project}",
            group.label,
            f"/apps?group={quote(group.label, safe='')}",
            [live.name for _, live in group.members],
        )
        if group.project is not None
        else (
            f"container:{live.name}",
            live.name,
            f"/containers/{quote(live.name, safe='')}",
            [live.name],
        )
        for group in groups
        for live in (
            [group.members[0][1]]
            if group.project is not None
            else [m[1] for m in group.members]
        )
    ]


def _collect_app_metrics(
    groups: Sequence[LiveGroup], sampler: Sampler
) -> tuple[list[AppMetric], list[AppMetric], list[AppMetric]]:
    """Aggregate live CPU, Memory, and Disk I/O totals per app in one pass."""
    cpu_items: list[AppMetric] = []
    mem_items: list[AppMetric] = []
    io_items: list[AppMetric] = []
    for key, label, path, names in app_entries(groups):
        cpu_sum = mem_sum = io_sum = 0.0
        for name in names:
            item = sampler.containers.get(name)
            if item is None:
                continue
            cpu_sum += item.cpu_percent or 0.0
            mem_sum += float(item.mem_used)
            io_sum += disk_io_bps(item.disk_read_bps, item.disk_write_bps) or 0.0
        for target, val in (
            (cpu_items, cpu_sum),
            (mem_items, mem_sum),
            (io_items, io_sum),
        ):
            if val > 0:
                target.append(AppMetric(key=key, label=label, value=val, path=path))
    for items in (cpu_items, mem_items, io_items):
        items.sort(key=lambda item: (-item.value, item.label))
    return cpu_items, mem_items, io_items


def build_slices(
    apps: Sequence[AppMetric],
    vm_total: float | None,
    format_value: Callable[[float], str],
) -> list[BreakdownSlice]:
    top = apps[:TOP_APPS]
    top_sum = sum(item.value for item in top)
    rest_sum = sum(item.value for item in apps[TOP_APPS:])
    tracked_sum = top_sum + rest_sum
    overhead = max(vm_total - tracked_sum, 0.0) if vm_total is not None else 0.0
    grand_total = tracked_sum + overhead
    if grand_total <= 0:
        return []

    raw: list[tuple[str, str, float, SliceKind, str | None]] = [
        (item.key, item.label, item.value, "app", item.path) for item in top
    ]
    if rest_sum > 0:
        raw.append(("other", OTHER_APPS_LABEL, rest_sum, "other", None))
    if overhead > 0:
        raw.append(("overhead", VM_OVERHEAD_LABEL, overhead, "overhead", None))

    return [
        BreakdownSlice(
            key=key,
            label=label,
            value_label=format_value(val),
            share_percent=round(val / grand_total * 100.0, 1),
            kind=kind,
            path=path,
        )
        for key, label, val, kind, path in raw
    ]


def build_breakdown(
    groups: Sequence[LiveGroup], sampler: Sampler, cores: int
) -> BreakdownOut:
    """Live Top-5 app breakdown (+ Other + VM overhead) for CPU, Memory and Disk I/O."""
    vm = sampler.vm
    cpu_items, mem_items, io_items = _collect_app_metrics(groups, sampler)
    vm_io = None if vm is None else disk_io_bps(vm.disk_read_bps, vm.disk_write_bps)

    return BreakdownOut(
        cpu=build_slices(
            cpu_items,
            vm.cpu_percent if vm is not None else None,
            lambda val: cpu_label(val, cores_used(val, cores)),
        ),
        memory=build_slices(
            mem_items,
            float(vm.mem_used) if vm is not None else None,
            lambda val: bytes_label(round(val)),
        ),
        disk_io=build_slices(io_items, vm_io, rate_label),
    )


def _stacked_chart(
    key: str,
    title: str,
    unit: Unit,
    max_val: float | None,
    slot_count: int,
    app_slots: dict[str, list[float | None]],
    vm_slots: list[float | None],
) -> ChartOut:
    # Rank apps by total usage across all non-null slots.
    ranked = sorted(
        (
            (total, app)
            for app, values in app_slots.items()
            if (total := sum(v for v in values if v is not None)) > 0
        ),
        key=lambda item: (-item[0], item[1]),
    )
    top_apps = [app for _, app in ranked[:TOP_APPS]]
    other_apps = [app for _, app in ranked[TOP_APPS:]]

    series: list[SeriesOut] = [
        SeriesOut(key=f"app:{app}", label=app, values=app_slots[app])
        for app in top_apps
    ]

    if other_apps:
        other_vals: list[float | None] = [None] * slot_count
        for app in other_apps:
            for i, val in enumerate(app_slots[app]):
                if val is not None:
                    prev = other_vals[i]
                    other_vals[i] = val if prev is None else prev + val
        series.append(SeriesOut(key="other", label=OTHER_APPS_LABEL, values=other_vals))

    tracked = [0.0] * slot_count
    for values in app_slots.values():
        for i, val in enumerate(values):
            if val is not None:
                tracked[i] += val

    overhead_vals: list[float | None] = [None] * slot_count
    has_overhead = False
    for i, vm_val in enumerate(vm_slots):
        if vm_val is None:
            continue
        diff = max(vm_val - tracked[i], 0.0)
        overhead_vals[i] = diff
        if diff > 0:
            has_overhead = True
    if has_overhead:
        series.append(
            SeriesOut(key="overhead", label=VM_OVERHEAD_LABEL, values=overhead_vals)
        )

    return ChartOut(
        key=key,
        title=title,
        unit=unit,
        max=max_val,
        series=series,
        stacked=True,
    )


_Slots = dict[str, list[float | None]]
_SampleRow = Row[int, datetime, float | None, int, float | None, float | None]


def _enabled_apps(session: Session) -> dict[int, str]:
    """The app of each enabled container: container id -> compose project or name."""
    rows = session.exec(
        select(Container.id, Container.compose_project, Container.name).where(
            Container.host_id == LOCAL_HOST_ID, col(Container.enabled).is_(True)
        )
    ).all()
    return {cid: (project or name) for cid, project, name in rows if cid is not None}


def _app_slots(
    sample_rows: Sequence[_SampleRow], apps: Mapping[int, str], slots: TimeSlots
) -> tuple[_Slots, _Slots, _Slots]:
    """CPU, Memory and Disk I/O by app and time slot: the sum of the app containers."""
    cpu: _Slots = {}
    mem: _Slots = {}
    io: _Slots = {}
    count = slots.count

    def add(store: _Slots, app: str, idx: int, val: float | None) -> None:
        if val is None:
            return
        arr = store.setdefault(app, [None] * count)
        prev = arr[idx]
        arr[idx] = val if prev is None else prev + val

    for cid, sample_time, cpu_pct, mem_used, disk_read, disk_write in sample_rows:
        app, idx = apps[cid], slots.index(sample_time)
        add(cpu, app, idx, cpu_pct)
        add(mem, app, idx, float(mem_used))
        add(io, app, idx, disk_io_bps(disk_read, disk_write))
    return cpu, mem, io


def _vm_slots(
    vm_rows: Sequence[VmSample], indices: Sequence[int], count: int
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    """VM CPU, Memory and Disk I/O by time slot."""
    cpu: list[float | None] = [None] * count
    mem: list[float | None] = [None] * count
    io: list[float | None] = [None] * count
    for idx, row in zip(indices, vm_rows, strict=True):
        cpu[idx] = row.cpu_percent
        mem[idx] = float(row.mem_used)
        io[idx] = disk_io_bps(row.disk_read_bps, row.disk_write_bps)
    return cpu, mem, io


def vm_history_by_app(session: Session, range_key: RangeKey) -> HistoryOut:
    """VM charts with CPU, Memory and Disk I/O stacked by Top 5 apps + Other + VM overhead."""
    slots = TimeSlots(range_key)
    vm_rows = session.exec(
        select_samples(VmSample, slots.tier, slots.start, slots.end).where(
            VmSample.host_id == LOCAL_HOST_ID
        )
    ).all()
    apps = _enabled_apps(session)
    sample_rows: Sequence[_SampleRow] = (
        session.connection()
        .execute(
            sa_select(
                col(ContainerSample.container_id),
                col(ContainerSample.time),
                col(ContainerSample.cpu_percent),
                col(ContainerSample.mem_used),
                col(ContainerSample.disk_read_bps),
                col(ContainerSample.disk_write_bps),
            )
            .where(
                col(ContainerSample.tier) == slots.tier,
                col(ContainerSample.time) >= slots.start,
                col(ContainerSample.time) < slots.end,
                col(ContainerSample.container_id).in_(apps),
            )
            .order_by(col(ContainerSample.time))
        )
        .all()
        if apps
        else ()
    )
    app_cpu, app_mem, app_io = _app_slots(sample_rows, apps, slots)
    vm_indices = [slots.index(row.time) for row in vm_rows]
    vm_cpu, vm_mem, vm_io = _vm_slots(vm_rows, vm_indices, slots.count)

    charts = [
        _stacked_chart("cpu", "CPU", "percent", 100, slots.count, app_cpu, vm_cpu),
        _stacked_chart(
            "memory",
            "Memory",
            "bytes",
            float(vm_rows[-1].mem_total) if vm_rows else None,
            slots.count,
            app_mem,
            vm_mem,
        ),
        _stacked_chart(
            "disk_io", "Disk I/O", "bytes_per_second", None, slots.count, app_io, vm_io
        ),
        network_chart(slots.count, vm_indices, vm_rows),
        load_chart(slots.count, vm_indices, vm_rows).model_copy(
            update={"note": LOAD_NOTE}
        ),
    ]
    return build_history(range_key, slots, bool(vm_rows), charts)

"""Per-app resource breakdown (live Top 5 + Other + VM overhead) and stacked history."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote

from pydantic import BaseModel
from sqlmodel import Session, col, select

from wt.db import LOCAL_HOST_ID
from wt.db.models import Container, ContainerSample, VmSample
from wt.docker.inventory import LiveGroup
from wt.metrics.calc import cores_used
from wt.metrics.history import (
    ChartOut,
    HistoryOut,
    RangeKey,
    SeriesOut,
    TimeSlots,
    Unit,
    build_history,
    build_series,
    load_chart,
)
from wt.metrics.labels import bytes_label, cpu_label, rate_label
from wt.metrics.sampler import Sampler
from wt.metrics.store import select_samples

TOP_APPS = 5
OTHER_APPS_LABEL = "Other apps"
VM_OVERHEAD_LABEL = "VM overhead"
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
    """Live per-app breakdown for CPU, Memory and Disk I/O."""

    cpu: list[BreakdownSlice]
    memory: list[BreakdownSlice]
    disk_io: list[BreakdownSlice]


@dataclass(frozen=True)
class _AppMetric:
    key: str
    label: str
    value: float
    path: str


def _app_totals(
    groups: Sequence[LiveGroup],
    sampler: Sampler,
    extract: Callable[[str], float | None],
) -> list[_AppMetric]:
    items: list[_AppMetric] = []
    for group in groups:
        if group.project is not None:
            total_val = 0.0
            for _, live in group.members:
                val = extract(live.name)
                if val is not None:
                    total_val += val
            if total_val > 0:
                items.append(
                    _AppMetric(
                        key=f"app:{group.project}",
                        label=group.label,
                        value=total_val,
                        path=f"/apps?group={quote(group.label, safe='')}",
                    )
                )
        else:
            for _, live in group.members:
                val = extract(live.name)
                if val is not None and val > 0:
                    items.append(
                        _AppMetric(
                            key=f"container:{live.name}",
                            label=live.name,
                            value=val,
                            path=f"/containers/{quote(live.name, safe='')}",
                        )
                    )
    items.sort(key=lambda item: (-item.value, item.label))
    return items


def _build_slices(
    apps: Sequence[_AppMetric],
    vm_total: float | None,
    format_value: Callable[[float], str],
) -> list[BreakdownSlice]:
    top = list(apps[:TOP_APPS])
    rest_sum = sum(item.value for item in apps[TOP_APPS:])
    tracked_sum = sum(item.value for item in apps)
    overhead = max(vm_total - tracked_sum, 0.0) if vm_total is not None else 0.0

    raw: list[tuple[str, str, float, SliceKind, str | None]] = [
        (item.key, item.label, item.value, "app", item.path) for item in top
    ]
    if rest_sum > 0:
        raw.append(("other", OTHER_APPS_LABEL, rest_sum, "other", None))
    if overhead > 0:
        raw.append(("overhead", VM_OVERHEAD_LABEL, overhead, "overhead", None))

    grand_total = sum(val for _, _, val, _, _ in raw)
    if grand_total <= 0:
        return []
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

    def get_cpu(name: str) -> float | None:
        item = sampler.containers.get(name)
        return None if item is None else item.cpu_percent

    def get_mem(name: str) -> float | None:
        item = sampler.containers.get(name)
        return None if item is None else float(item.mem_used)

    def get_io(name: str) -> float | None:
        item = sampler.containers.get(name)
        if item is None or (item.disk_read_bps is None and item.disk_write_bps is None):
            return None
        return (item.disk_read_bps or 0.0) + (item.disk_write_bps or 0.0)

    vm_io: float | None = None
    if vm is not None and (
        vm.disk_read_bps is not None or vm.disk_write_bps is not None
    ):
        vm_io = (vm.disk_read_bps or 0.0) + (vm.disk_write_bps or 0.0)

    return BreakdownOut(
        cpu=_build_slices(
            _app_totals(groups, sampler, get_cpu),
            vm.cpu_percent if vm is not None else None,
            lambda val: cpu_label(val, cores_used(val, cores)),
        ),
        memory=_build_slices(
            _app_totals(groups, sampler, get_mem),
            float(vm.mem_used) if vm is not None else None,
            lambda val: bytes_label(round(val)),
        ),
        disk_io=_build_slices(
            _app_totals(groups, sampler, get_io),
            vm_io,
            rate_label,
        ),
    )


def _stacked_chart(
    *,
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
            (sum(v for v in values if v is not None), app)
            for app, values in app_slots.items()
        ),
        key=lambda item: (-item[0], item[1]),
    )
    ranked = [(total, app) for total, app in ranked if total > 0]
    top_apps = [app for _, app in ranked[:TOP_APPS]]
    other_apps = [app for _, app in ranked[TOP_APPS:]]

    series: list[SeriesOut] = [
        SeriesOut(key=f"app:{app}", label=app, values=app_slots[app])
        for app in top_apps
    ]

    if other_apps:
        other_vals: list[float | None] = [None] * slot_count
        for i in range(slot_count):
            parts = [
                app_slots[app][i] for app in other_apps if app_slots[app][i] is not None
            ]
            if parts:
                other_vals[i] = sum(v for v in parts if v is not None)
        series.append(SeriesOut(key="other", label=OTHER_APPS_LABEL, values=other_vals))

    overhead_vals: list[float | None] = [None] * slot_count
    has_overhead = False
    for i in range(slot_count):
        vm_val = vm_slots[i]
        if vm_val is None:
            continue
        tracked = sum(
            app_slots[app][i] or 0.0
            for app in app_slots
            if app_slots[app][i] is not None
        )
        diff = max(vm_val - tracked, 0.0)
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


def vm_history_by_app(session: Session, range_key: RangeKey) -> HistoryOut:
    """VM charts with CPU, Memory and Disk I/O stacked by Top 5 apps + Other + VM overhead."""
    slots = TimeSlots(range_key)
    vm_rows = list(
        session.exec(
            select_samples(VmSample, slots.tier, slots.start, slots.end).where(
                VmSample.host_id == LOCAL_HOST_ID
            )
        ).all()
    )
    containers = {
        row.id: (row.compose_project or row.name)
        for row in session.exec(
            select(Container).where(
                Container.host_id == LOCAL_HOST_ID, col(Container.enabled).is_(True)
            )
        ).all()
        if row.id is not None
    }
    sample_rows: list[ContainerSample] = []
    if containers:
        sample_rows = list(
            session.exec(
                select_samples(
                    ContainerSample, slots.tier, slots.start, slots.end
                ).where(col(ContainerSample.container_id).in_(containers))
            ).all()
        )

    cpu_by_app: dict[str, list[float | None]] = {}
    mem_by_app: dict[str, list[float | None]] = {}
    io_by_app: dict[str, list[float | None]] = {}

    def add_slot(
        store: dict[str, list[float | None]], app: str, idx: int, val: float | None
    ) -> None:
        if val is None:
            return
        arr = store.setdefault(app, [None] * slots.count)
        arr[idx] = val if arr[idx] is None else (arr[idx] or 0.0) + val

    for srow in sample_rows:
        app = containers[srow.container_id]
        idx = slots.index(srow.time)
        add_slot(cpu_by_app, app, idx, srow.cpu_percent)
        add_slot(mem_by_app, app, idx, float(srow.mem_used))
        if srow.disk_read_bps is not None or srow.disk_write_bps is not None:
            add_slot(
                io_by_app,
                app,
                idx,
                (srow.disk_read_bps or 0.0) + (srow.disk_write_bps or 0.0),
            )

    vm_cpu: list[float | None] = [None] * slots.count
    vm_mem: list[float | None] = [None] * slots.count
    vm_io: list[float | None] = [None] * slots.count
    for vrow in vm_rows:
        idx = slots.index(vrow.time)
        vm_cpu[idx] = vrow.cpu_percent
        vm_mem[idx] = float(vrow.mem_used)
        if vrow.disk_read_bps is not None or vrow.disk_write_bps is not None:
            vm_io[idx] = (vrow.disk_read_bps or 0.0) + (vrow.disk_write_bps or 0.0)

    mem_max = float(vm_rows[-1].mem_total) if vm_rows else None
    network_chart = ChartOut(
        key="network",
        title="Network",
        unit="bytes_per_second",
        max=None,
        series=[
            build_series(slots, vm_rows, "rx", "In", lambda r: r.net_rx_bps),
            build_series(slots, vm_rows, "tx", "Out", lambda r: r.net_tx_bps),
        ],
    )
    vm_load = load_chart(slots, vm_rows).model_copy(update={"note": LOAD_NOTE})
    charts = [
        _stacked_chart(
            key="cpu",
            title="CPU",
            unit="percent",
            max_val=100,
            slot_count=slots.count,
            app_slots=cpu_by_app,
            vm_slots=vm_cpu,
        ),
        _stacked_chart(
            key="memory",
            title="Memory",
            unit="bytes",
            max_val=mem_max,
            slot_count=slots.count,
            app_slots=mem_by_app,
            vm_slots=vm_mem,
        ),
        _stacked_chart(
            key="disk_io",
            title="Disk I/O",
            unit="bytes_per_second",
            max_val=None,
            slot_count=slots.count,
            app_slots=io_by_app,
            vm_slots=vm_io,
        ),
        network_chart,
        vm_load,
    ]
    return build_history(range_key, slots, bool(vm_rows), charts)

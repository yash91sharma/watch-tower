"""Per-app resource breakdown (live Top 5 + Other + VM overhead) and stacked history."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote

from pydantic import BaseModel
from sqlalchemy import select as sa_select
from sqlmodel import Session, col

from wt.db import local_containers
from wt.db.models import ContainerSample, VmSample
from wt.docker.inventory import LiveGroup
from wt.docker.parse import container_path
from wt.metrics.calc import ContainerValues, cores_used, disk_io_bps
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
    vm_rows,
)
from wt.metrics.labels import VM_OVERHEAD_LABEL, bytes_label, cpu_label, rate_label
from wt.metrics.sampler import Sampler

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
class App:
    """A Compose project, or a container with no project."""

    key: str
    label: str
    # Its page in the UI.
    path: str
    container_names: list[str]


@dataclass(frozen=True)
class AppMetric:
    app: App
    value: float


def list_apps(groups: Sequence[LiveGroup]) -> list[App]:
    apps: list[App] = []
    for group in groups:
        names = [live.name for _, live in group.members]
        if group.project is not None:
            path = f"/apps?group={quote(group.label, safe='')}"
            apps.append(App(f"app:{group.project}", group.label, path, names))
        else:
            apps += [
                App(f"container:{name}", name, container_path(name), [name])
                for name in names
            ]
    return apps


def rank_apps(metrics: Iterable[AppMetric]) -> list[AppMetric]:
    """The apps with a value, the largest first."""
    return sorted(
        (item for item in metrics if item.value > 0),
        key=lambda item: (-item.value, item.app.label),
    )


def build_slices(
    apps: Sequence[AppMetric],
    vm_total: float | None,
    format_value: Callable[[float], str],
) -> list[BreakdownSlice]:
    """The top 5 apps, the other apps and the VM overhead. `apps`: the largest first."""
    top = apps[:TOP_APPS]
    top_sum = sum(item.value for item in top)
    rest_sum = sum(item.value for item in apps[TOP_APPS:])
    tracked_sum = top_sum + rest_sum
    overhead = max(vm_total - tracked_sum, 0.0) if vm_total is not None else 0.0
    grand_total = tracked_sum + overhead
    if grand_total <= 0:
        return []

    def make_slice(
        kind: SliceKind, key: str, label: str, value: float, path: str | None = None
    ) -> BreakdownSlice:
        return BreakdownSlice(
            key=key,
            label=label,
            value_label=format_value(value),
            share_percent=round(value / grand_total * 100.0, 1),
            kind=kind,
            path=path,
        )

    slices = [
        make_slice("app", item.app.key, item.app.label, item.value, item.app.path)
        for item in top
    ]
    if rest_sum > 0:
        slices.append(make_slice("other", "other", OTHER_APPS_LABEL, rest_sum))
    if overhead > 0:
        slices.append(make_slice("overhead", "overhead", VM_OVERHEAD_LABEL, overhead))
    return slices


def build_breakdown(
    groups: Sequence[LiveGroup], sampler: Sampler, cores: int
) -> BreakdownOut:
    """Live Top-5 app breakdown (+ Other + VM overhead) for CPU, Memory and Disk I/O."""
    vm = sampler.vm
    apps = list_apps(groups)

    def rank(value: Callable[[ContainerValues], float]) -> list[AppMetric]:
        """The apps by the sum of a value of their containers."""
        return rank_apps(
            AppMetric(
                app,
                sum(
                    value(item)
                    for name in app.container_names
                    if (item := sampler.containers.get(name)) is not None
                ),
            )
            for app in apps
        )

    return BreakdownOut(
        cpu=build_slices(
            rank(lambda item: item.cpu_percent or 0.0),
            vm.cpu_percent if vm is not None else None,
            lambda value: cpu_label(value, cores_used(value, cores)),
        ),
        memory=build_slices(
            rank(lambda item: item.mem_used),
            vm.mem_used if vm is not None else None,
            lambda value: bytes_label(round(value)),
        ),
        disk_io=build_slices(
            rank(
                lambda item: disk_io_bps(item.disk_read_bps, item.disk_write_bps) or 0.0
            ),
            disk_io_bps(vm.disk_read_bps, vm.disk_write_bps)
            if vm is not None
            else None,
            rate_label,
        ),
    )


# One value per time slot. None: no value in the slot.
_Slots = list[float | None]


def _add_slots(series: Iterable[_Slots], count: int) -> _Slots:
    """The sum of the series in each time slot."""
    result: _Slots = [None] * count
    for values in series:
        for index, value in enumerate(values):
            if value is not None:
                before = result[index]
                result[index] = value if before is None else before + value
    return result


@dataclass(frozen=True)
class _Usage:
    """The CPU, memory and disk I/O of a container, an app or the VM."""

    cpu: _Slots
    memory: _Slots
    disk_io: _Slots

    @classmethod
    def empty(cls, count: int) -> _Usage:
        return cls([None] * count, [None] * count, [None] * count)

    @classmethod
    def total(cls, items: Sequence[_Usage], count: int) -> _Usage:
        return cls(
            _add_slots((item.cpu for item in items), count),
            _add_slots((item.memory for item in items), count),
            _add_slots((item.disk_io for item in items), count),
        )


def _stacked_chart(
    key: str,
    title: str,
    unit: Unit,
    max_value: float | None,
    apps: Mapping[str, _Slots],
    vm: _Slots,
) -> ChartOut:
    """The top 5 apps, the other apps and the VM overhead."""
    totals = {app: sum(v for v in apps[app] if v is not None) for app in apps}
    ranked = sorted(
        (app for app, total in totals.items() if total > 0),
        key=lambda app: (-totals[app], app),
    )
    series = [
        SeriesOut(key=f"app:{app}", label=app, values=apps[app])
        for app in ranked[:TOP_APPS]
    ]
    if others := ranked[TOP_APPS:]:
        values = _add_slots((apps[app] for app in others), len(vm))
        series.append(SeriesOut(key="other", label=OTHER_APPS_LABEL, values=values))

    tracked = _add_slots(apps.values(), len(vm))
    overhead = [
        None if total is None else max(total - (used or 0.0), 0.0)
        for total, used in zip(vm, tracked, strict=True)
    ]
    if any(overhead):
        series.append(
            SeriesOut(key="overhead", label=VM_OVERHEAD_LABEL, values=overhead)
        )
    return ChartOut(
        key=key, title=title, unit=unit, max=max_value, series=series, stacked=True
    )


def _app_usage(session: Session, slots: TimeSlots) -> dict[str, _Usage]:
    """The usage of each app: the sum of its enabled containers."""
    labels = {
        row.id: row.app_label
        for row in local_containers(session)
        if row.enabled and row.id is not None
    }
    rows = session.connection().execute(
        sa_select(
            col(ContainerSample.container_id),
            col(ContainerSample.time),
            col(ContainerSample.cpu_percent),
            col(ContainerSample.mem_used),
            col(ContainerSample.disk_read_bps),
            col(ContainerSample.disk_write_bps),
        ).where(
            col(ContainerSample.tier) == slots.tier,
            col(ContainerSample.time) >= slots.start,
            col(ContainerSample.time) < slots.end,
            col(ContainerSample.container_id).in_(labels),
        )
    )
    containers: dict[int, _Usage] = {}
    for container_id, time, cpu, memory, disk_read, disk_write in rows:
        usage = containers.get(container_id)
        if usage is None:
            usage = containers[container_id] = _Usage.empty(slots.count)
        index = slots.index(time)
        usage.cpu[index] = cpu
        usage.memory[index] = memory
        usage.disk_io[index] = disk_io_bps(disk_read, disk_write)

    apps: dict[str, list[_Usage]] = {}
    for container_id, usage in containers.items():
        apps.setdefault(labels[container_id], []).append(usage)
    return {
        app: items[0] if len(items) == 1 else _Usage.total(items, slots.count)
        for app, items in apps.items()
    }


def _vm_usage(rows: Sequence[VmSample], slots: TimeSlots) -> _Usage:
    usage = _Usage.empty(slots.count)
    for row in rows:
        index = slots.index(row.time)
        usage.cpu[index] = row.cpu_percent
        usage.memory[index] = row.mem_used
        usage.disk_io[index] = disk_io_bps(row.disk_read_bps, row.disk_write_bps)
    return usage


def vm_history_by_app(session: Session, range_key: RangeKey) -> HistoryOut:
    """VM charts with CPU, Memory and Disk I/O stacked by Top 5 apps + Other + VM overhead."""
    slots = TimeSlots(range_key)
    rows = vm_rows(session, slots)
    vm = _vm_usage(rows, slots)
    apps = _app_usage(session, slots)
    charts = [
        _stacked_chart(
            "cpu",
            "CPU",
            "percent",
            100,
            {app: usage.cpu for app, usage in apps.items()},
            vm.cpu,
        ),
        _stacked_chart(
            "memory",
            "Memory",
            "bytes",
            rows[-1].mem_total if rows else None,
            {app: usage.memory for app, usage in apps.items()},
            vm.memory,
        ),
        _stacked_chart(
            "disk_io",
            "Disk I/O",
            "bytes_per_second",
            None,
            {app: usage.disk_io for app, usage in apps.items()},
            vm.disk_io,
        ),
        network_chart(slots, rows),
        load_chart(slots, rows, LOAD_NOTE),
    ]
    return build_history(slots, bool(rows), charts)

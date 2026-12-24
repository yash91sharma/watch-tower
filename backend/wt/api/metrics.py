"""Metrics API: the current values and the history of the VM, the apps and the containers.

The backend makes all values and labels. The current values come from the sampler (in
memory). The UI fetches them again on each `metrics {kind: current}` message, and the
history (sparklines, charts) on each `metrics {kind: history}` message.
"""

from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlmodel import Session

from wt import clock
from wt.alerts.monitor import active_alerts
from wt.api.deps import Ctx, get_live
from wt.db.models import AlertKind, AlertTrigger, ResourceAlert, Severity
from wt.docker.inventory import LiveGroup
from wt.metrics.breakdown import BreakdownOut, build_breakdown, vm_history_by_app
from wt.metrics.calc import ContainerValues, cores_used
from wt.metrics.history import (
    RANGES,
    HistoryOut,
    RangeKey,
    RangeOut,
    SparklinesOut,
    container_history,
    sparklines,
    vm_history,
)
from wt.metrics.labels import (
    bytes_label,
    cpu_label,
    disk_io_label,
    load_label,
    network_label,
    uptime_label,
    used_of_label,
)
from wt.metrics.sampler import Sampler
from wt.metrics.traffic import ErrorsOut, errors_history, traffic_history
from wt.metrics.traffic_overview import (
    TrafficOverviewOut,
    traffic_breakdown,
    traffic_overview,
)

router = APIRouter(prefix="/metrics", tags=["metrics"])

# The query `?range=`. The name in Python is range_key, because `range` is a built-in.
RangeQuery = Annotated[RangeKey, Query(alias="range")]
OverviewSort = Literal["name", "cpu", "memory"]
HistoryView = Literal["total", "by_app"]


class VmOut(BaseModel):
    """The current values of the Docker VM. The percents are for bars (0-100)."""

    cpu_percent: float | None
    cpu_label: str
    mem_percent: float
    mem_label: str
    # The memory of the containers that WT shows.
    containers_mem_label: str
    # None if the VM has no swap.
    swap_percent: float | None
    swap_label: str
    disk_percent: float
    disk_label: str
    disk_io_label: str
    network_label: str
    load_label: str
    uptime_label: str


class ContainerUsage(BaseModel):
    """The current values of a container. "-" labels: the container does not run, or WT
    has no value yet.
    """

    name: str
    state: str
    cpu_label: str
    # Used of the limit, for example "18.4 MiB / 7.8 GiB".
    mem_label: str
    # Only the used memory, for example "18.4 MiB" (for narrow table columns).
    mem_used_label: str
    network_label: str
    disk_io_label: str


class GroupUsage(BaseModel):
    """A Compose group with the sums of its containers."""

    label: str
    cpu_label: str
    mem_label: str
    containers: list[ContainerUsage]


class CountsOut(BaseModel):
    # The apps: the Compose projects, plus the containers with no project.
    apps_label: str
    # The running and all containers that WT shows (not the excluded ones).
    containers_label: str


class ResourceAlertOut(BaseModel):
    """One active resource alert shown in the Overview banner."""

    id: int
    alert_key: str
    kind: AlertKind
    severity: Severity
    trigger: AlertTrigger
    title: str
    message: str
    detail: str
    app_label: str | None
    container_name: str | None
    path: str | None
    started_at: datetime


class OverviewOut(BaseModel):
    vm: VmOut | None
    counts: CountsOut
    groups: list[GroupUsage]
    ranges: list[RangeOut]
    active_alerts: list[ResourceAlertOut]
    breakdown: BreakdownOut
    # The Traffic (24 h) tiles. None: no requests and no error lines in 24 hours.
    traffic: TrafficOverviewOut | None


def _percent(part: int, whole: int) -> float | None:
    return part / whole * 100 if whole > 0 else None


def vm_out(sampler: Sampler) -> VmOut | None:
    vm = sampler.vm
    if vm is None:
        return None
    rx, tx = sampler.vm_network()
    containers_mem = sum(item.mem_used for item in sampler.containers.values())
    return VmOut(
        cpu_percent=vm.cpu_percent,
        cpu_label=cpu_label(vm.cpu_percent, cores_used(vm.cpu_percent, vm.cores)),
        mem_percent=_percent(vm.mem_used, vm.mem_total) or 0.0,
        mem_label=used_of_label(vm.mem_used, vm.mem_total),
        containers_mem_label=bytes_label(containers_mem),
        swap_percent=_percent(vm.swap_used, vm.swap_total),
        swap_label=used_of_label(vm.swap_used, vm.swap_total),
        disk_percent=_percent(vm.disk_used, vm.disk_total) or 0.0,
        disk_label=used_of_label(vm.disk_used, vm.disk_total),
        disk_io_label=disk_io_label(vm.disk_read_bps, vm.disk_write_bps),
        network_label=network_label(rx, tx),
        load_label=load_label(vm.load_1, vm.load_5, vm.load_15),
        uptime_label=uptime_label(vm.uptime_seconds),
    )


def _container_usage(
    name: str, state: str, values: ContainerValues | None
) -> ContainerUsage:
    if values is None:
        return ContainerUsage(
            name=name,
            state=state,
            cpu_label="-",
            mem_label="-",
            mem_used_label="-",
            network_label="-",
            disk_io_label="-",
        )
    cpu = values.cpu_percent
    return ContainerUsage(
        name=name,
        state=state,
        cpu_label=cpu_label(cpu, cores_used(cpu, values.cpus)),
        mem_label=used_of_label(values.mem_used, values.mem_limit),
        mem_used_label=bytes_label(values.mem_used),
        network_label=network_label(values.net_rx_bps, values.net_tx_bps),
        disk_io_label=disk_io_label(values.disk_read_bps, values.disk_write_bps),
    )


def _alert_out(row: ResourceAlert) -> ResourceAlertOut:
    assert row.id is not None  # noqa: S101
    path: str | None = None
    if row.container_name is not None:
        path = f"/containers/{quote(row.container_name, safe='')}"
    return ResourceAlertOut(
        id=row.id,
        alert_key=row.alert_key,
        kind=row.kind,
        severity=row.severity,
        trigger=row.trigger,
        title=row.title,
        message=row.message,
        detail=row.detail,
        app_label=row.app_label,
        container_name=row.container_name,
        path=path,
        started_at=row.started_at,
    )


def _sort_value(item: ContainerValues | None, sort: OverviewSort) -> float:
    if item is None:
        return -1.0
    if sort == "cpu":
        return -1.0 if item.cpu_percent is None else item.cpu_percent
    return float(item.mem_used)


def _group_usage(
    group: LiveGroup, sampler: Sampler, cores: int, sort: OverviewSort
) -> tuple[float, GroupUsage]:
    """The group with its containers. Returns `(sort_key, GroupUsage)`."""
    pairs = [(live, sampler.containers.get(live.name)) for _, live in group.members]
    if sort != "name":
        pairs.sort(key=lambda pair: (-_sort_value(pair[1], sort), pair[0].name))
    cpu: float | None = None
    mem: int | None = None
    for _, item in pairs:
        if item is None:
            continue
        if item.cpu_percent is not None:
            cpu = item.cpu_percent if cpu is None else cpu + item.cpu_percent
        mem = item.mem_used if mem is None else mem + item.mem_used
    group_key = -1.0
    if sort == "cpu":
        group_key = -1.0 if cpu is None else cpu
    elif sort == "memory":
        group_key = -1.0 if mem is None else float(mem)
    return (
        group_key,
        GroupUsage(
            label=group.label,
            cpu_label=cpu_label(cpu, cores_used(cpu, cores)),
            mem_label=bytes_label(mem),
            containers=[
                _container_usage(live.name, live.state, item) for live, item in pairs
            ],
        ),
    )


@router.get("/overview")
def get_overview(ctx: Ctx, sort: OverviewSort = "name") -> OverviewOut:
    """The current values, the counts, active alerts, app breakdown and groups."""
    sampler = ctx.sampler
    with Session(ctx.engine) as session:
        groups = ctx.inventory.live_groups(session)
        alerts = active_alerts(session)
        now = clock.now()
        traffic = traffic_overview(session, groups, now)
        requests, errors = traffic_breakdown(session, groups, now)
    cores = sampler.cores
    breakdown = build_breakdown(groups, sampler, cores)
    breakdown.requests, breakdown.errors = requests, errors
    apps = running = count = 0
    for group in groups:
        apps += 1 if group.project is not None else len(group.members)
        count += len(group.members)
        running += sum(1 for _, live in group.members if live.state == "running")
    built = [_group_usage(group, sampler, cores, sort) for group in groups]
    if sort != "name":
        built.sort(key=lambda pair: (-pair[0], pair[1].label))
    return OverviewOut(
        vm=vm_out(sampler),
        counts=CountsOut(
            apps_label=f"{apps} app" if apps == 1 else f"{apps} apps",
            containers_label=f"{running} running of {count} containers",
        ),
        groups=[usage for _, usage in built],
        ranges=RANGES,
        active_alerts=[_alert_out(row) for row in alerts],
        breakdown=breakdown,
        traffic=traffic,
    )


@router.get("/sparklines")
def get_sparklines(ctx: Ctx) -> SparklinesOut:
    """CPU and memory of the last 60 full minutes (the `1m` rows) for each container.
    The current minute is not in it: WT saves it at the next minute.
    """
    with Session(ctx.engine) as session:
        return sparklines(session, ctx.inventory)


@router.get("/vm/history")
def get_vm_history(
    range_key: RangeQuery, ctx: Ctx, view: HistoryView = "total"
) -> HistoryOut:
    """The VM charts of a range: total or stacked by app."""
    with Session(ctx.engine) as session:
        if view == "by_app":
            return vm_history_by_app(session, range_key)
        return vm_history(session, range_key)


@router.get("/containers/{name}/history")
def get_container_history(name: str, range_key: RangeQuery, ctx: Ctx) -> HistoryOut:
    """The container charts of a range: CPU, memory, network and disk I/O. 404 if the
    container is not in Docker now. The history stays after a recreate (same name).
    """
    with Session(ctx.engine) as session:
        row, _ = get_live(session, ctx.inventory, name)
        assert row.id is not None  # noqa: S101
        return container_history(session, row.id, name, range_key)


@router.get("/containers/{name}/traffic")
def get_container_traffic(name: str, range_key: RangeQuery, ctx: Ctx) -> HistoryOut:
    """The Traffic charts of a container (from the Traefik access log). No charts when
    the app has no requests in the range. 404 if the container is not in Docker now.
    """
    with Session(ctx.engine) as session:
        row, _ = get_live(session, ctx.inventory, name)
        assert row.id is not None  # noqa: S101
        return traffic_history(session, row.id, name, range_key)


@router.get("/containers/{name}/errors")
def get_container_errors(name: str, range_key: RangeQuery, ctx: Ctx) -> ErrorsOut:
    """The chart of the error and warning lines and the top 20 error types of a
    container. 404 if the container is not in Docker now.
    """
    with Session(ctx.engine) as session:
        row, _ = get_live(session, ctx.inventory, name)
        assert row.id is not None  # noqa: S101
        return errors_history(session, row.id, name, range_key, clock.now())

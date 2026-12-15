"""Resource alert monitor: evaluates 1-minute metrics, runs LLM triage and dispatches alerts."""

import asyncio
import logging
from bisect import bisect_left
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Engine, func
from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select, update

from wt import clock
from wt.alerts.attribute import (
    Attribution,
    ContainerMetricsWindow,
    attribute_finding,
    deduplicate_findings,
)
from wt.alerts.detect import (
    GAP_POINT,
    SignalEval,
    SignalFinding,
    VmPoint,
    alert_key,
    eval_container_cpu,
    eval_container_memory,
    eval_vm_cpu,
    eval_vm_disk,
    eval_vm_load,
    eval_vm_memory,
    eval_vm_swap,
)
from wt.alerts.presets import PresetRules, preset_rules
from wt.alerts.triage import MAX_LOG_LINES, triage_alert
from wt.bus import Bus, Topic
from wt.config import Env, Settings, watch_settings
from wt.db import LOCAL_HOST_ID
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
from wt.docker.types import (
    ContainerNotFoundError,
    DockerApi,
    DockerUnavailableError,
)
from wt.metrics.calc import cores_used, disk_io_bps, mean
from wt.metrics.store import select_samples
from wt.notify.dispatch import notify_resource_alert

log = logging.getLogger(__name__)

LOOKBACK = timedelta(hours=24)
MEM_GROWTH_WINDOW = timedelta(minutes=60)
LOG_LOOKBACK = timedelta(minutes=10)
COOLDOWN_ANOMALY = timedelta(minutes=30)
COOLDOWN_THRESHOLD = timedelta(minutes=15)


@dataclass(frozen=True)
class _Snapshot:
    vm_points: list[VmPoint]
    vm_cpu: float | None
    vm_mem_used: int
    vm_mem_total: int
    vm_mem_percent: float
    container_cpu_cores: dict[str, list[float | None]]
    container_mem_pct: dict[str, list[float | None]]
    windows: list[ContainerMetricsWindow]
    active: dict[str, ResourceAlert]
    last_resolved: dict[str, datetime]


def active_alerts(session: Session) -> list[ResourceAlert]:
    """Active alerts for the local host, critical first, then newest first."""
    rows = list(
        session.exec(
            select(ResourceAlert).where(
                ResourceAlert.host_id == LOCAL_HOST_ID,
                col(ResourceAlert.resolved_at).is_(None),
            )
        ).all()
    )
    rows.sort(
        key=lambda row: (
            0 if row.severity is Severity.CRITICAL else 1,
            -row.started_at.timestamp(),
        )
    )
    return rows


def _pct(part: int, whole: int) -> float:
    return (part / whole * 100.0) if whole > 0 else 0.0


def _running_containers(
    session: Session, inventory: Inventory
) -> dict[int, tuple[str, str]]:
    """The running containers: container id -> (name, app)."""
    running: dict[int, tuple[str, str]] = {}
    for row, live in inventory.live_rows(session):
        if live.state == "running" and row.id is not None:
            running[row.id] = (row.name, row.compose_project or row.name)
    return running


def _last_resolved(session: Session, now: datetime) -> dict[str, datetime]:
    """The newest resolve time of each alert key in the cooldown window."""
    rows = session.exec(
        select(ResourceAlert.alert_key, func.max(ResourceAlert.resolved_at))
        .where(
            ResourceAlert.host_id == LOCAL_HOST_ID,
            col(ResourceAlert.resolved_at).is_not(None),
            col(ResourceAlert.resolved_at) >= now - COOLDOWN_ANOMALY,
        )
        .group_by(col(ResourceAlert.alert_key))
    ).all()
    return {key: resolved for key, resolved in rows if resolved is not None}


# Rows further apart than this have a gap: WT or the container did not run. One missed
# minute is not a gap: a poll at a 60 s interval can miss a minute. In the series, a gap is
# None (GAP_POINT for the VM), so no alert window joins the rows before and after it.
MAX_ROW_GAP = timedelta(minutes=2)


def _is_gap(earlier: datetime, later: datetime) -> bool:
    return later - earlier > MAX_ROW_GAP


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
        mem_percent=_pct(row.mem_used, row.mem_total),
        load_ratio=(row.load_5 / cores) if cores > 0 else None,
        disk_percent=_pct(row.disk_used, row.disk_total),
        swap_percent=_pct(row.swap_used, row.swap_total)
        if row.swap_total > 0
        else None,
    )


# (time, cpu_percent, mem_used, mem_limit, disk_read_bps, disk_write_bps)
_ContainerPoint = tuple[datetime, float | None, int, int, float | None, float | None]


def _container_window(
    name: str,
    app: str,
    rows: Sequence[_ContainerPoint],
    window_start: datetime,
    growth_start: datetime,
) -> ContainerMetricsWindow:
    """The recent values of one container, for the alert attribution. `rows` is not empty."""
    rec_idx = bisect_left(rows, window_start, key=lambda r: r[0])
    recent = rows[rec_idx:] if rec_idx < len(rows) else rows[-1:]
    grow_idx = bisect_left(rows, growth_start, key=lambda r: r[0])
    growth_first = rows[grow_idx][2] if grow_idx < len(rows) else rows[-1][2]
    io_total = sum(disk_io_bps(r[4], r[5]) or 0.0 for r in recent)
    return ContainerMetricsWindow(
        name=name,
        app_label=app,
        cpu_percent=mean(r[1] for r in recent),
        cpu_baseline=None,
        mem_bytes=recent[-1][2],
        mem_growth_bytes=max(rows[-1][2] - growth_first, 0),
        disk_io_bps=io_total / len(recent),
    )


def _load_snapshot(
    engine: Engine,
    inventory: Inventory,
    now: datetime,
    cores: int,
    rules: PresetRules,
) -> _Snapshot:
    """Load the alert inputs: 24 h of 1-minute rows, the active and the resolved alerts.

    The 24 h of container rows are many (1,440 rows for each container). So WT reads them
    one at a time. Of each row, it keeps only the CPU and memory values for the
    baselines. It keeps the full row only for the alert and growth windows, and the last
    row of each container.
    """
    start = now - LOOKBACK
    window_start = now - timedelta(minutes=rules.trigger_minutes)
    growth_start = now - MEM_GROWTH_WINDOW
    keep_start = min(window_start, growth_start)
    with Session(engine) as session:
        vm_rows = session.exec(
            select_samples(VmSample, MetricTier.MINUTE, start, now).where(
                VmSample.host_id == LOCAL_HOST_ID
            )
        ).all()
        latest_vm = vm_rows[-1] if vm_rows else None
        vm_mem_total = latest_vm.mem_total if latest_vm is not None else 0
        vm_mem_used = latest_vm.mem_used if latest_vm is not None else 0

        running = _running_containers(session, inventory)
        cpu_by_id: dict[int, list[float | None]] = {cid: [] for cid in running}
        mem_by_id: dict[int, list[float | None]] = {cid: [] for cid in running}
        recent_by_id: dict[int, list[_ContainerPoint]] = {cid: [] for cid in running}
        last_by_id: dict[int, _ContainerPoint] = {}
        sample_rows = (
            session.connection().execute(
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
                    col(ContainerSample.time) < now,
                    col(ContainerSample.container_id).in_(running),
                )
                .order_by(col(ContainerSample.time))
            )
            if running
            else ()
        )
        for (
            cid,
            sample_time,
            cpu_pct,
            mem_used,
            mem_limit,
            disk_read,
            disk_write,
        ) in sample_rows:
            point = (sample_time, cpu_pct, mem_used, mem_limit, disk_read, disk_write)
            last = last_by_id.get(cid)
            if last is not None and _is_gap(last[0], sample_time):
                cpu_by_id[cid].append(None)
                mem_by_id[cid].append(None)
            cpu_by_id[cid].append(cores_used(cpu_pct, cores) if cores > 0 else None)
            mem_by_id[cid].append(
                _pct(mem_used, mem_limit) if 0 < mem_limit < vm_mem_total else None
            )
            if sample_time >= keep_start:
                recent_by_id[cid].append(point)
            last_by_id[cid] = point
        active = {row.alert_key: row for row in active_alerts(session)}
        last_resolved = _last_resolved(session, now)

    cpu_cores: dict[str, list[float | None]] = {}
    mem_pct: dict[str, list[float | None]] = {}
    windows: list[ContainerMetricsWindow] = []
    minute = now.replace(second=0, microsecond=0)
    for cid, (name, app) in running.items():
        cpu_cores[name] = cpu_by_id[cid]
        mem_pct[name] = mem_by_id[cid]
        if cid in last_by_id and _is_gap(last_by_id[cid][0], minute):
            cpu_cores[name].append(None)
            mem_pct[name].append(None)
        if cid in last_by_id:
            # With no recent row, the window uses the last row (see _container_window).
            rows = recent_by_id[cid] or [last_by_id[cid]]
            windows.append(
                _container_window(name, app, rows, window_start, growth_start)
            )

    return _Snapshot(
        vm_points=_vm_points(vm_rows, cores, minute),
        vm_cpu=latest_vm.cpu_percent if latest_vm is not None else None,
        vm_mem_used=vm_mem_used,
        vm_mem_total=vm_mem_total,
        vm_mem_percent=_pct(vm_mem_used, vm_mem_total),
        container_cpu_cores=cpu_cores,
        container_mem_pct=mem_pct,
        windows=windows,
        active=active,
        last_resolved=last_resolved,
    )


def _resolve_active(
    engine: Engine, now: datetime, keys: set[str] | None = None
) -> bool:
    stmt = (
        update(ResourceAlert)
        .where(
            col(ResourceAlert.host_id) == LOCAL_HOST_ID,
            col(ResourceAlert.resolved_at).is_(None),
        )
        .values(resolved_at=now)
    )
    if keys is not None:
        stmt = stmt.where(col(ResourceAlert.alert_key).in_(keys))
    with Session(engine) as session:
        result = session.exec(stmt)
        session.commit()
    return result.rowcount > 0


def _save_alert(
    engine: Engine,
    finding: SignalFinding,
    attribution: Attribution,
    message: str,
    llm_used: bool,
    now: datetime,
) -> int:
    row = ResourceAlert(
        host_id=LOCAL_HOST_ID,
        alert_key=finding.alert_key,
        kind=finding.kind,
        severity=finding.severity,
        trigger=finding.trigger,
        container_name=attribution.top_container,
        app_label=attribution.top_app,
        title=attribution.title,
        message=message,
        detail=attribution.detail,
        llm_used=llm_used,
        started_at=now,
        resolved_at=None,
        notified_at=None,
    )
    with Session(engine) as session:
        session.add(row)
        session.flush()
        assert row.id is not None  # noqa: S101
        alert_id = row.id
        session.commit()
        return alert_id


def _mark_alert_notified(engine: Engine, alert_id: int, now: datetime) -> None:
    with Session(engine) as session:
        session.exec(
            update(ResourceAlert)
            .where(col(ResourceAlert.id) == alert_id)
            .values(notified_at=now)
        )
        session.commit()


async def fetch_container_logs(
    docker_factory: Callable[[], DockerApi], name: str, now: datetime
) -> list[str]:
    client = docker_factory()
    lines: list[str] = []
    try:
        async for line in client.logs(
            name, tail=MAX_LOG_LINES, since=now - LOG_LOOKBACK, follow=False
        ):
            lines.append(line.text)
    except ContainerNotFoundError, DockerUnavailableError:
        return []
    finally:
        await client.close()
    return lines


class AlertMonitor:
    """Evaluates 1-minute samples, manages active alerts and triggers triage + push."""

    def __init__(
        self,
        engine: Engine,
        env: Env,
        inventory: Inventory,
        bus: Bus,
        docker_factory: Callable[[], DockerApi],
        settings: Settings,
    ) -> None:
        self._engine = engine
        self._env = env
        self._inventory = inventory
        self._bus = bus
        self._docker_factory = docker_factory
        self.settings = settings
        self._lock = asyncio.Lock()

    async def apply_settings(self, settings: Settings) -> None:
        """Update settings. Switching to `off` resolves active alerts silently."""
        self.settings = settings
        if settings.alert_preset == "off":
            changed = await asyncio.to_thread(
                _resolve_active, self._engine, clock.now()
            )
            if changed:
                self._bus.publish(Topic.NOTIFICATION)

    async def evaluate(self, cores: int) -> None:
        """Evaluate all signals using the latest 1-minute history."""
        async with self._lock:
            rules = preset_rules(self.settings.alert_preset)
            now = clock.now()
            if rules is None:
                return
            snapshot = await asyncio.to_thread(
                _load_snapshot, self._engine, self._inventory, now, cores, rules
            )
            if not snapshot.vm_points:
                return

            evals = _evaluate_signals(snapshot, rules)
            to_resolve = {
                key
                for key in snapshot.active
                if key not in evals or evals[key].recovered
            }
            if to_resolve and await asyncio.to_thread(
                _resolve_active, self._engine, now, to_resolve
            ):
                self._bus.publish(Topic.NOTIFICATION)

            candidates = _select_candidates(evals, snapshot, now)
            if not candidates:
                return

            attributions = {
                finding.alert_key: attribute_finding(
                    finding,
                    snapshot.windows,
                    vm_cpu=snapshot.vm_cpu,
                    vm_mem_bytes=snapshot.vm_mem_used,
                    vm_mem_total=snapshot.vm_mem_total,
                )
                for finding in candidates
            }
            active_vm_culprits = {
                key: row.container_name
                for key, row in snapshot.active.items()
                if key in (alert_key(AlertKind.VM_CPU), alert_key(AlertKind.VM_MEMORY))
            }
            to_open = deduplicate_findings(candidates, attributions, active_vm_culprits)

            async def fetch_logs(container_name: str) -> list[str]:
                return await fetch_container_logs(
                    self._docker_factory, container_name, now
                )

            for finding in to_open:
                attribution = attributions[finding.alert_key]
                message, llm_used = await triage_alert(
                    finding,
                    attribution,
                    snapshot.vm_mem_percent,
                    self.settings,
                    self._env.llm_api_key,
                    self._env.docker_host,
                    fetch_logs=fetch_logs,
                )
                alert_id = await asyncio.to_thread(
                    _save_alert,
                    self._engine,
                    finding,
                    attribution,
                    message,
                    llm_used,
                    now,
                )
                if await notify_resource_alert(
                    title=attribution.title,
                    body=message,
                    severity=finding.severity,
                    container_name=attribution.top_container,
                    engine=self._engine,
                    env=self._env,
                    bus=self._bus,
                ):
                    await asyncio.to_thread(
                        _mark_alert_notified, self._engine, alert_id, now
                    )


def _evaluate_signals(snapshot: _Snapshot, rules: PresetRules) -> dict[str, SignalEval]:
    evals: dict[str, SignalEval] = {
        alert_key(AlertKind.VM_CPU): eval_vm_cpu(snapshot.vm_points, rules),
        alert_key(AlertKind.VM_MEMORY): eval_vm_memory(snapshot.vm_points, rules),
        alert_key(AlertKind.VM_LOAD): eval_vm_load(snapshot.vm_points, rules),
        alert_key(AlertKind.VM_DISK): eval_vm_disk(snapshot.vm_points, rules),
        alert_key(AlertKind.VM_SWAP): eval_vm_swap(snapshot.vm_points, rules),
    }
    for name, series in snapshot.container_cpu_cores.items():
        evals[alert_key(AlertKind.CONTAINER_CPU, name)] = eval_container_cpu(
            name, series, rules
        )
    for name, series in snapshot.container_mem_pct.items():
        evals[alert_key(AlertKind.CONTAINER_MEMORY, name)] = eval_container_memory(
            name, series, rules
        )
    return evals


def _select_candidates(
    evals: dict[str, SignalEval], snapshot: _Snapshot, now: datetime
) -> list[SignalFinding]:
    """Filter newly triggered findings (not active, outside cooldown)."""
    candidates: list[SignalFinding] = []
    for key, ev in evals.items():
        finding = ev.triggered
        if finding is None or key in snapshot.active:
            continue
        cooldown = (
            COOLDOWN_THRESHOLD
            if finding.trigger is AlertTrigger.THRESHOLD
            else COOLDOWN_ANOMALY
        )
        prev = snapshot.last_resolved.get(key)
        if prev is not None and now - prev < cooldown:
            continue
        candidates.append(finding)
    return candidates


async def run_alerts(monitor: AlertMonitor, engine: Engine, bus: Bus) -> None:
    """Keep `monitor.settings` in sync with settings changes."""
    await watch_settings(engine, bus, monitor.apply_settings)

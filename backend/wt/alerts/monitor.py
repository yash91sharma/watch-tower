"""Resource alert monitor: evaluates 1-minute metrics, runs LLM triage and dispatches alerts."""

import asyncio
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Engine
from sqlmodel import Session, col, select, update

from wt import clock
from wt.alerts.attribute import (
    Attribution,
    ContainerMetricsWindow,
    attribute_finding,
    deduplicate_findings,
)
from wt.alerts.detect import (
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
        select(ResourceAlert)
        .where(
            ResourceAlert.host_id == LOCAL_HOST_ID,
            col(ResourceAlert.resolved_at).is_not(None),
            col(ResourceAlert.resolved_at) >= now - COOLDOWN_ANOMALY,
        )
        .order_by(col(ResourceAlert.resolved_at))
    ).all()
    return {
        row.alert_key: row.resolved_at for row in rows if row.resolved_at is not None
    }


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


def _container_window(
    name: str,
    app: str,
    rows: Sequence[ContainerSample],
    window_start: datetime,
    growth_start: datetime,
) -> ContainerMetricsWindow:
    """The recent values of one container, for the alert attribution. `rows` is not empty."""
    recent = [r for r in rows if r.time >= window_start] or rows[-1:]
    growth_rows = [r for r in rows if r.time >= growth_start] or rows[-1:]
    io_values = [disk_io_bps(r.disk_read_bps, r.disk_write_bps) or 0.0 for r in recent]
    return ContainerMetricsWindow(
        name=name,
        app_label=app,
        cpu_percent=mean(r.cpu_percent for r in recent),
        cpu_baseline=None,
        mem_bytes=recent[-1].mem_used,
        mem_growth_bytes=max(growth_rows[-1].mem_used - growth_rows[0].mem_used, 0),
        disk_io_bps=sum(io_values) / len(io_values),
    )


def _load_snapshot(
    engine: Engine,
    inventory: Inventory,
    now: datetime,
    cores: int,
    rules: PresetRules,
) -> _Snapshot:
    start = now - LOOKBACK
    with Session(engine) as session:
        vm_rows = list(
            session.exec(
                select_samples(VmSample, MetricTier.MINUTE, start, now).where(
                    VmSample.host_id == LOCAL_HOST_ID
                )
            ).all()
        )
        running = _running_containers(session, inventory)
        sample_rows = session.exec(
            select_samples(ContainerSample, MetricTier.MINUTE, start, now).where(
                col(ContainerSample.container_id).in_(running)
            )
        ).all()
        active = {row.alert_key: row for row in active_alerts(session)}
        last_resolved = _last_resolved(session, now)

    latest_vm = vm_rows[-1] if vm_rows else None
    vm_mem_total = latest_vm.mem_total if latest_vm is not None else 0
    vm_mem_used = latest_vm.mem_used if latest_vm is not None else 0

    per_container: dict[int, list[ContainerSample]] = {cid: [] for cid in running}
    for srow in sample_rows:
        per_container[srow.container_id].append(srow)

    window_start = now - timedelta(minutes=rules.trigger_minutes)
    growth_start = now - MEM_GROWTH_WINDOW
    cpu_cores: dict[str, list[float | None]] = {}
    mem_pct: dict[str, list[float | None]] = {}
    windows: list[ContainerMetricsWindow] = []
    for cid, (name, app) in running.items():
        rows = per_container[cid]
        cpu_cores[name] = [
            cores_used(r.cpu_percent, cores) if cores > 0 else None for r in rows
        ]
        mem_pct[name] = [
            _pct(r.mem_used, r.mem_limit) if 0 < r.mem_limit < vm_mem_total else None
            for r in rows
        ]
        if rows:
            windows.append(
                _container_window(name, app, rows, window_start, growth_start)
            )

    return _Snapshot(
        vm_points=[_vm_point(row, cores) for row in vm_rows],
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


def _resolve_keys(engine: Engine, keys: set[str], now: datetime) -> bool:
    if not keys:
        return False
    with Session(engine) as session:
        rows = list(
            session.exec(
                select(ResourceAlert).where(
                    ResourceAlert.host_id == LOCAL_HOST_ID,
                    col(ResourceAlert.resolved_at).is_(None),
                    col(ResourceAlert.alert_key).in_(keys),
                )
            ).all()
        )
        for row in rows:
            row.resolved_at = now
            session.add(row)
        session.commit()
    return bool(rows)


def _resolve_all_active(engine: Engine, now: datetime) -> bool:
    with Session(engine) as session:
        rows = active_alerts(session)
        if not rows:
            return False
        for row in rows:
            row.resolved_at = now
            session.add(row)
        session.commit()
    return True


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
        session.commit()
        session.refresh(row)
        assert row.id is not None  # noqa: S101
        return row.id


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
                _resolve_all_active, self._engine, clock.now()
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

            evals: dict[str, SignalEval] = {
                alert_key(AlertKind.VM_CPU): eval_vm_cpu(snapshot.vm_points, rules),
                alert_key(AlertKind.VM_MEMORY): eval_vm_memory(
                    snapshot.vm_points, rules
                ),
                alert_key(AlertKind.VM_LOAD): eval_vm_load(snapshot.vm_points, rules),
                alert_key(AlertKind.VM_DISK): eval_vm_disk(snapshot.vm_points, rules),
                alert_key(AlertKind.VM_SWAP): eval_vm_swap(snapshot.vm_points, rules),
            }
            for name, series in snapshot.container_cpu_cores.items():
                evals[alert_key(AlertKind.CONTAINER_CPU, name)] = eval_container_cpu(
                    name, series, rules
                )
            for name, series in snapshot.container_mem_pct.items():
                evals[alert_key(AlertKind.CONTAINER_MEMORY, name)] = (
                    eval_container_memory(name, series, rules)
                )

            # Resolve alerts whose signal recovered or whose container stopped.
            to_resolve = {
                key
                for key in snapshot.active
                if key not in evals or evals[key].recovered
            }
            if await asyncio.to_thread(_resolve_keys, self._engine, to_resolve, now):
                self._bus.publish(Topic.NOTIFICATION)

            # Filter newly triggered findings (not active, outside cooldown).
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
                sent = await notify_resource_alert(
                    title=attribution.title,
                    body=message,
                    severity=finding.severity,
                    container_name=attribution.top_container,
                    engine=self._engine,
                    env=self._env,
                    bus=self._bus,
                )
                if sent:
                    await asyncio.to_thread(
                        _mark_alert_notified, self._engine, alert_id, now
                    )


async def run_alerts(monitor: AlertMonitor, engine: Engine, bus: Bus) -> None:
    """Keep `monitor.settings` in sync with settings changes."""
    await watch_settings(engine, bus, monitor.apply_settings)

"""Resource alert monitor: evaluates 1-minute metrics, runs LLM triage and dispatches alerts."""

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Engine

from wt import clock
from wt.alerts.attribute import Attribution, attribute_finding, deduplicate_findings
from wt.alerts.detect import (
    SignalEval,
    SignalFinding,
    alert_key,
    disk_level_reached,
    eval_container_cpu,
    eval_container_memory,
    eval_vm_cpu,
    eval_vm_disk,
    eval_vm_load,
    eval_vm_memory,
    eval_vm_swap,
)
from wt.alerts.presets import PresetRules, preset_rules
from wt.alerts.snapshot import RESOURCE_KINDS, Snapshot, load_snapshot
from wt.alerts.store import (
    AlertState,
    mark_alerts_notified,
    raise_alert,
    resolve_alerts,
    save_alert,
    save_impacts,
    save_llm_lines,
)
from wt.alerts.traffic import (
    TRAFFIC_KINDS,
    TrafficEval,
    TrafficFinding,
    TrafficRules,
    alert_lines,
    evaluate_app,
    traffic_rules,
)
from wt.alerts.traffic_data import load_traffic_snapshot, with_failed_logins
from wt.alerts.triage import (
    AlertText,
    PushText,
    fetch_container_logs,
    push_text,
)
from wt.bus import Bus, Topic
from wt.config import Env, Settings, watch_settings
from wt.db import LOCAL_HOST_ID
from wt.db.models import AlertKind, AlertTrigger, ResourceAlert, Severity
from wt.docker.inventory import Inventory
from wt.docker.types import DockerApi
from wt.logs.reader import FailedLogin
from wt.notify.dispatch import notify_resource_alert
from wt.notify.queue import PushQueue


@dataclass(frozen=True)
class _Opened:
    """An alert that opened or became worse in this check. All alerts of a check go into
    1 push.
    """

    alert_id: int
    severity: Severity
    text: AlertText


def _no_failed_logins(_name: str) -> list[FailedLogin]:
    return []


class AlertMonitor:
    """Checks the resource and the traffic alerts each minute, opens and closes them,
    and sends 1 push for all alerts that open in the same minute. An open disk alert
    sends a push again at each level of `DISK_LEVELS`.
    """

    def __init__(
        self,
        engine: Engine,
        env: Env,
        push_queue: PushQueue,
        inventory: Inventory,
        bus: Bus,
        docker_factory: Callable[[], DockerApi],
        settings: Settings,
        failed_logins: Callable[[str], list[FailedLogin]] | None = None,
    ) -> None:
        self._engine = engine
        self._env = env
        self._push_queue = push_queue
        self._inventory = inventory
        self._bus = bus
        self._docker_factory = docker_factory
        self.settings = settings
        # The failed logins of an app (from the log reader), for the alert text.
        self._failed_logins = failed_logins or _no_failed_logins
        self._lock = asyncio.Lock()

    async def apply_settings(self, settings: Settings) -> None:
        """Update settings. A preset set to `off` closes its active alerts silently."""
        self.settings = settings
        kinds: frozenset[AlertKind] = frozenset()
        if settings.alert_preset == "off":
            kinds |= RESOURCE_KINDS
        if settings.traffic_alert_preset == "off":
            kinds |= frozenset(TRAFFIC_KINDS)
        if kinds and await asyncio.to_thread(
            resolve_alerts, self._engine, clock.now(), kinds=kinds
        ):
            self._bus.publish(Topic.NOTIFICATION)

    async def evaluate(self, cores: int) -> None:
        """Check all alerts with the latest 1-minute rows."""
        async with self._lock:
            now = clock.now()
            opened: list[_Opened] = []
            rules = preset_rules(self.settings.alert_preset)
            if rules is not None:
                opened += await self._evaluate_resources(cores, rules, now)
            traffic = traffic_rules(self.settings.traffic_alert_preset)
            if traffic is not None:
                opened += await self._evaluate_traffic(traffic, now)
            if opened:
                await self._notify(opened, now)
            await asyncio.to_thread(save_impacts, self._engine, now)

    async def _evaluate_resources(
        self, cores: int, rules: PresetRules, now: datetime
    ) -> list[_Opened]:
        snapshot = await asyncio.to_thread(
            load_snapshot, self._engine, self._inventory, now, cores, rules
        )
        if not snapshot.vm_points:
            return []
        evals = _evaluate_signals(snapshot, rules)
        await self._resolve(snapshot.alerts, evals, now)
        disk = snapshot.alerts.active.get(alert_key(AlertKind.VM_DISK))
        worse = (
            {disk.alert_key: disk.id}
            if disk is not None and disk_level_reached(snapshot.vm_points, rules)
            else {}
        )
        findings = [
            item.triggered
            for key, item in evals.items()
            if item.triggered is not None
            and (
                key in worse
                or snapshot.alerts.can_open(key, item.triggered.trigger, now)
            )
        ]
        return [
            await self._open(
                _resource_alert(finding, attribution, now),
                open_id=worse.get(finding.alert_key),
            )
            for finding, attribution in _attribute(findings, snapshot)
        ]

    async def _evaluate_traffic(
        self, rules: TrafficRules, now: datetime
    ) -> list[_Opened]:
        snapshot = await asyncio.to_thread(
            load_traffic_snapshot, self._engine, self._inventory, now
        )
        evals: dict[str, TrafficEval] = {}
        labels: dict[str, str] = {}
        for app in snapshot.apps:
            extra = with_failed_logins(app.extra, self._failed_logins(app.name))
            labels[app.name] = app.app_label
            for kind, result in evaluate_app(
                app.name,
                app.windows,
                app.minutes,
                app.normal,
                rules,
                app.settings,
                extra,
            ).items():
                evals[alert_key(kind, app.name)] = result
        await self._resolve(snapshot.alerts, evals, now)
        return [
            await self._open(
                _traffic_alert(finding, labels[finding.container_name], now),
                finding.error_types,
            )
            for key, result in evals.items()
            if (finding := result.triggered) is not None
            and snapshot.alerts.can_open(key, AlertTrigger.THRESHOLD, now)
        ]

    async def _resolve(
        self,
        alerts: AlertState,
        evals: Mapping[str, SignalEval | TrafficEval],
        now: datetime,
    ) -> None:
        """Close the open alerts that recovered, or that WT does not check now."""
        keys = {
            key for key in alerts.active if key not in evals or evals[key].recovered
        }
        if keys and await asyncio.to_thread(
            resolve_alerts, self._engine, now, keys=keys
        ):
            self._bus.publish(Topic.NOTIFICATION)

    async def _open(
        self,
        row: ResourceAlert,
        error_types: tuple[str, ...] = (),
        open_id: int | None = None,
    ) -> _Opened:
        """Save a new alert, or the new values of the open alert `open_id`."""
        severity = row.severity
        text = AlertText(
            title=row.title,
            detail=row.detail,
            message=row.message,
            container_name=row.container_name,
            error_types=error_types,
        )
        if open_id is None:
            alert_id = await asyncio.to_thread(save_alert, self._engine, row)
        else:
            alert_id = await asyncio.to_thread(raise_alert, self._engine, open_id, row)
        return _Opened(alert_id, severity, text)

    async def _notify(self, opened: list[_Opened], now: datetime) -> None:
        """1 push for all alerts that opened in this check, with 1 LLM call for its text.
        With 2 or more alerts, the push has the LLM summary (or 1 line for each alert,
        critical first) and opens the Overview. The bell shows the LLM line of each alert.
        """
        ordered = sorted(
            opened, key=lambda item: item.severity is not Severity.CRITICAL
        )
        texts = [item.text for item in ordered]
        alert_ids = [item.alert_id for item in ordered]
        try:
            reply = await push_text(
                texts,
                self.settings,
                self._env.llm_api_key,
                self._env.docker_host,
                fetch_logs=lambda name: fetch_container_logs(
                    self._docker_factory, name, now
                ),
            )
        except asyncio.CancelledError:
            # WT stops. The alert is saved as open, so WT would not send it again.
            await self._send(ordered, None, at_stop=True)
            raise
        if reply is not None:
            await asyncio.to_thread(
                save_llm_lines, self._engine, alert_ids, reply.lines
            )
        await self._send(ordered, reply)

    async def _send(
        self, ordered: list[_Opened], reply: PushText | None, *, at_stop: bool = False
    ) -> None:
        """Send the push, with the LLM texts or (with no reply) the fixed texts."""
        texts = [item.text for item in ordered]
        alert_ids = [item.alert_id for item in ordered]
        if len(texts) == 1:
            title, container = texts[0].title, texts[0].container_name
            body = reply.lines[0] if reply is not None else texts[0].message
        else:
            title, container = f"{len(texts)} alerts", None
            body = (
                reply.summary
                if reply is not None
                else alert_lines([text.title for text in texts])
            )

        async def on_sent() -> None:
            await asyncio.to_thread(
                mark_alerts_notified, self._engine, alert_ids, clock.now()
            )

        await notify_resource_alert(
            title=title,
            body=body,
            # The critical alerts are first.
            severity=ordered[0].severity,
            container_name=container,
            queue=self._push_queue,
            engine=self._engine,
            bus=self._bus,
            on_sent=on_sent,
            at_stop=at_stop,
        )


def _evaluate_signals(snapshot: Snapshot, rules: PresetRules) -> dict[str, SignalEval]:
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


def _attribute(
    findings: list[SignalFinding], snapshot: Snapshot
) -> list[tuple[SignalFinding, Attribution]]:
    """The findings to open, each with its app and texts. A container alert that a VM alert
    covers does not open.
    """
    attributions = {
        finding.alert_key: attribute_finding(
            finding,
            snapshot.windows,
            vm_cpu=snapshot.vm_cpu,
            vm_mem_bytes=snapshot.vm_mem_used,
            vm_mem_total=snapshot.vm_mem_total,
        )
        for finding in findings
    }
    active_culprits = {
        key: row.container_name for key, row in snapshot.alerts.active.items()
    }
    return [
        (finding, attributions[finding.alert_key])
        for finding in deduplicate_findings(findings, attributions, active_culprits)
    ]


def _resource_alert(
    finding: SignalFinding, attribution: Attribution, now: datetime
) -> ResourceAlert:
    return ResourceAlert(
        host_id=LOCAL_HOST_ID,
        alert_key=finding.alert_key,
        kind=finding.kind,
        severity=finding.severity,
        trigger=finding.trigger,
        container_name=attribution.top_container,
        app_label=attribution.top_app,
        title=attribution.title,
        message=attribution.fallback_message,
        detail=attribution.detail,
        started_at=now,
    )


def _traffic_alert(
    finding: TrafficFinding, app_label: str, now: datetime
) -> ResourceAlert:
    return ResourceAlert(
        host_id=LOCAL_HOST_ID,
        alert_key=finding.alert_key,
        kind=finding.kind,
        severity=finding.severity,
        trigger=AlertTrigger.THRESHOLD,
        container_name=finding.container_name,
        app_label=app_label,
        title=finding.title,
        message=finding.message,
        detail=finding.detail,
        started_at=now,
    )


async def run_alerts(monitor: AlertMonitor, engine: Engine, bus: Bus) -> None:
    """Keep `monitor.settings` in sync with settings changes."""
    await watch_settings(engine, bus, monitor.apply_settings)

"""Pure app/container attribution and VM-to-container alert deduplication."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from wt.alerts.detect import SignalFinding, alert_key
from wt.db.models import AlertKind, AlertTrigger
from wt.metrics.labels import VM_OVERHEAD_LABEL, bytes_label, rate_label

# Minimum untracked share before attributing a VM spike to untracked VM overhead.
CPU_OVERHEAD_MIN_GAP = 15.0
MEM_OVERHEAD_MIN_GAP_RATIO = 0.20
# Minimum 60-minute growth (64 MiB) to call out a growing app on memory alerts.
MIN_MEM_GROWTH_BYTES = 64 * 1024 * 1024
# If VM CPU is below this during a Load alert, Disk I/O is likely driving the load.
LOAD_LOW_CPU_PERCENT = 30.0
TOP_CONTRIBUTOR_LIMIT = 3


@dataclass(frozen=True)
class ContainerMetricsWindow:
    """Aggregated recent metrics for one running container."""

    name: str
    app_label: str
    cpu_percent: float | None
    cpu_baseline: float | None
    mem_bytes: int
    mem_growth_bytes: int
    disk_io_bps: float


@dataclass(frozen=True)
class Attribution:
    """Resolved app/container culprit, deterministic title, detail and 1-line summary."""

    top_app: str | None
    top_container: str | None
    title: str
    detail: str
    fallback_message: str
    top_contributors: tuple[str, ...]


@dataclass(frozen=True)
class _AppBucket:
    app_label: str
    total: float
    top_container: str | None
    top_container_value: float


def _group_by_app(
    containers: Sequence[ContainerMetricsWindow],
    value_of: Mapping[str, float],
) -> list[_AppBucket]:
    totals: dict[str, float] = {}
    best: dict[str, tuple[str, float]] = {}
    for item in containers:
        val = value_of.get(item.name, 0.0)
        if val <= 0:
            continue
        totals[item.app_label] = totals.get(item.app_label, 0.0) + val
        prev = best.get(item.app_label)
        if prev is None or val > prev[1]:
            best[item.app_label] = (item.name, val)
    buckets = [
        _AppBucket(
            app_label=app,
            total=total,
            top_container=best[app][0],
            top_container_value=best[app][1],
        )
        for app, total in totals.items()
    ]
    buckets.sort(key=lambda b: (-b.total, b.app_label))
    return buckets


def _baseline_suffix(finding: SignalFinding, unit: str) -> str:
    if finding.baseline is None:
        return ""
    if unit == "%":
        return f" (baseline {finding.baseline:.0f}%)"
    return f" (baseline {finding.baseline:.2f}{unit})"


def _attribute_vm_cpu(
    finding: SignalFinding,
    containers: Sequence[ContainerMetricsWindow],
    vm_cpu: float | None,
) -> Attribution:
    values = {c.name: c.cpu_percent or 0.0 for c in containers}
    buckets = _group_by_app(containers, values)
    tracked_sum = sum(b.total for b in buckets)
    actual_vm = vm_cpu if vm_cpu is not None else finding.current
    overhead = max(actual_vm - tracked_sum, 0.0)
    if overhead >= CPU_OVERHEAD_MIN_GAP:
        buckets.append(
            _AppBucket(
                app_label=VM_OVERHEAD_LABEL,
                total=overhead,
                top_container=None,
                top_container_value=overhead,
            )
        )
        buckets.sort(key=lambda b: (-b.total, b.app_label))

    top = buckets[0] if buckets else None
    contributors = tuple(
        f"{b.app_label}: {b.total:.0f}%" for b in buckets[:TOP_CONTRIBUTOR_LIMIT]
    )
    title = "VM CPU spike" if finding.trigger is AlertTrigger.ANOMALY else "VM CPU high"
    base_txt = _baseline_suffix(finding, "%")
    top_txt = f" Top: {', '.join(contributors)}." if contributors else ""
    detail = f"VM CPU {finding.current:.0f}%{base_txt} for {finding.duration_minutes} min.{top_txt}"
    if top is None:
        fallback = (
            f"VM CPU is {finding.current:.0f}% for {finding.duration_minutes} min."
        )
    elif top.top_container is None:
        fallback = (
            f"VM CPU is {finding.current:.0f}% for {finding.duration_minutes} min, "
            f"mostly {VM_OVERHEAD_LABEL} ({top.total:.0f}%)."
        )
    else:
        fallback = (
            f"VM CPU is {finding.current:.0f}% for {finding.duration_minutes} min. "
            f"Top app: {top.app_label} ({top.top_container} at {top.top_container_value:.0f}%)."
        )
    return Attribution(
        top_app=top.app_label if top else None,
        top_container=top.top_container if top else None,
        title=title,
        detail=detail,
        fallback_message=fallback,
        top_contributors=contributors,
    )


def _attribute_vm_memory(
    finding: SignalFinding,
    containers: Sequence[ContainerMetricsWindow],
    vm_mem_bytes: int,
    vm_mem_total: int,
    *,
    is_swap: bool = False,
) -> Attribution:
    values = {c.name: float(c.mem_bytes) for c in containers}
    buckets = _group_by_app(containers, values)
    tracked_sum = sum(b.total for b in buckets)
    overhead = max(float(vm_mem_bytes) - tracked_sum, 0.0)
    if vm_mem_total > 0 and overhead >= vm_mem_total * MEM_OVERHEAD_MIN_GAP_RATIO:
        buckets.append(
            _AppBucket(
                app_label=VM_OVERHEAD_LABEL,
                total=overhead,
                top_container=None,
                top_container_value=overhead,
            )
        )
        buckets.sort(key=lambda b: (-b.total, b.app_label))

    growth_values = {c.name: float(c.mem_growth_bytes) for c in containers}
    growers = _group_by_app(containers, growth_values)
    fastest_grower = (
        growers[0] if growers and growers[0].total >= MIN_MEM_GROWTH_BYTES else None
    )

    top = buckets[0] if buckets else None
    contributors = tuple(
        f"{b.app_label}: {bytes_label(round(b.total))}"
        for b in buckets[:TOP_CONTRIBUTOR_LIMIT]
    )
    if is_swap:
        title = "VM swap high"
        subject = "VM swap"
    else:
        title = (
            "VM memory jump"
            if finding.trigger is AlertTrigger.ANOMALY
            else "VM memory high"
        )
        subject = "VM memory"

    base_txt = _baseline_suffix(finding, "%")
    top_txt = f" Top: {', '.join(contributors)}." if contributors else ""
    grow_txt = (
        f" Fastest growing: {fastest_grower.app_label} (+{bytes_label(round(fastest_grower.total))}/h)."
        if fastest_grower is not None and not is_swap
        else ""
    )
    detail = f"{subject} {finding.current:.0f}%{base_txt} for {finding.duration_minutes} min.{top_txt}{grow_txt}"
    if top is None:
        fallback = (
            f"{subject} is {finding.current:.0f}% for {finding.duration_minutes} min."
        )
    elif top.top_container is None:
        fallback = (
            f"{subject} is {finding.current:.0f}% for {finding.duration_minutes} min, "
            f"mostly {VM_OVERHEAD_LABEL} ({bytes_label(round(top.total))})."
        )
    else:
        fallback = (
            f"{subject} is {finding.current:.0f}% for {finding.duration_minutes} min. "
            f"Top app: {top.app_label} ({bytes_label(round(top.total))})."
        )
    return Attribution(
        top_app=top.app_label if top else None,
        top_container=top.top_container if top else None,
        title=title,
        detail=detail,
        fallback_message=fallback,
        top_contributors=contributors,
    )


def _attribute_vm_load(
    finding: SignalFinding,
    containers: Sequence[ContainerMetricsWindow],
    vm_cpu: float | None,
) -> Attribution:
    cpu_buckets = _group_by_app(
        containers, {c.name: c.cpu_percent or 0.0 for c in containers}
    )
    io_buckets = _group_by_app(containers, {c.name: c.disk_io_bps for c in containers})
    io_driven = (vm_cpu is not None and vm_cpu < LOAD_LOW_CPU_PERCENT) and bool(
        io_buckets
    )
    primary_buckets = io_buckets if io_driven else cpu_buckets
    driver = "Disk I/O" if io_driven else "CPU"
    top = primary_buckets[0] if primary_buckets else None
    if io_driven:
        contributors = tuple(
            f"{b.app_label}: {rate_label(b.total)}"
            for b in io_buckets[:TOP_CONTRIBUTOR_LIMIT]
        )
    else:
        contributors = tuple(
            f"{b.app_label}: {b.total:.0f}%"
            for b in cpu_buckets[:TOP_CONTRIBUTOR_LIMIT]
        )
    title = (
        "VM load spike" if finding.trigger is AlertTrigger.ANOMALY else "VM load high"
    )
    base_txt = _baseline_suffix(finding, "x")
    top_txt = f" Top {driver}: {', '.join(contributors)}." if contributors else ""
    detail = (
        f"VM load {finding.current:.2f}x cores{base_txt} for {finding.duration_minutes} min."
        f"{top_txt}"
    )
    if top is None:
        fallback = f"VM load is {finding.current:.2f}x cores for {finding.duration_minutes} min."
    else:
        fallback = (
            f"VM load is {finding.current:.2f}x cores for {finding.duration_minutes} min. "
            f"Top {driver} app: {top.app_label}."
        )
    return Attribution(
        top_app=top.app_label if top else None,
        top_container=top.top_container if top else None,
        title=title,
        detail=detail,
        fallback_message=fallback,
        top_contributors=contributors,
    )


def _attribute_container(
    finding: SignalFinding,
    containers: Sequence[ContainerMetricsWindow],
) -> Attribution:
    name = finding.container_name or ""
    match = next((c for c in containers if c.name == name), None)
    app_label = match.app_label if match is not None else name
    if finding.kind is AlertKind.CONTAINER_CPU:
        title = f"{name} CPU spike"
        base_txt = _baseline_suffix(finding, " cores")
        detail = (
            f"{name} ({app_label}) used {finding.current:.2f} cores{base_txt} "
            f"for {finding.duration_minutes} min."
        )
        fallback = f"{name} uses {finding.current:.2f} cores for {finding.duration_minutes} min."
        contributors = (f"{name}: {finding.current:.2f} cores",)
    else:
        title = f"{name} memory high"
        mem_txt = f" ({bytes_label(match.mem_bytes)})" if match is not None else ""
        detail = (
            f"{name} ({app_label}) is at {finding.current:.0f}% of its memory limit{mem_txt} "
            f"for {finding.duration_minutes} min."
        )
        fallback = (
            f"{name} uses {finding.current:.0f}% of its memory limit "
            f"for {finding.duration_minutes} min."
        )
        contributors = (f"{name}: {finding.current:.0f}% of limit",)
    return Attribution(
        top_app=app_label,
        top_container=name,
        title=title,
        detail=detail,
        fallback_message=fallback,
        top_contributors=contributors,
    )


def attribute_finding(
    finding: SignalFinding,
    containers: Sequence[ContainerMetricsWindow],
    *,
    vm_cpu: float | None,
    vm_mem_bytes: int,
    vm_mem_total: int,
) -> Attribution:
    """Build app attribution, title, detail and 1-line fallback message for `finding`."""
    if finding.kind is AlertKind.VM_CPU:
        return _attribute_vm_cpu(finding, containers, vm_cpu)
    if finding.kind is AlertKind.VM_MEMORY:
        return _attribute_vm_memory(finding, containers, vm_mem_bytes, vm_mem_total)
    if finding.kind is AlertKind.VM_SWAP:
        return _attribute_vm_memory(
            finding, containers, vm_mem_bytes, vm_mem_total, is_swap=True
        )
    if finding.kind is AlertKind.VM_LOAD:
        return _attribute_vm_load(finding, containers, vm_cpu)
    if finding.kind is AlertKind.VM_DISK:
        detail = f"VM disk is {finding.current:.0f}% full (limit {finding.cap:.0f}%)."
        fallback = (
            f"VM disk is {finding.current:.0f}% full. Remove unused images or logs."
        )
        return Attribution(
            top_app=None,
            top_container=None,
            title="VM disk space high",
            detail=detail,
            fallback_message=fallback,
            top_contributors=(),
        )
    return _attribute_container(finding, containers)


def deduplicate_findings(
    findings: Sequence[SignalFinding],
    attributions: Mapping[str, Attribution],
    active_vm_culprits: Mapping[str, str | None],
) -> list[SignalFinding]:
    """Drop container alerts already covered by an active or triggered VM alert."""
    cpu_key, mem_key = alert_key(AlertKind.VM_CPU), alert_key(AlertKind.VM_MEMORY)
    cpu_culprit = (
        attributions[cpu_key].top_container
        if cpu_key in attributions
        else active_vm_culprits.get(cpu_key)
    )
    mem_culprit = (
        attributions[mem_key].top_container
        if mem_key in attributions
        else active_vm_culprits.get(mem_key)
    )
    kept: list[SignalFinding] = []
    for finding in findings:
        if (
            finding.kind is AlertKind.CONTAINER_CPU
            and cpu_culprit is not None
            and finding.container_name == cpu_culprit
        ):
            continue
        if (
            finding.kind is AlertKind.CONTAINER_MEMORY
            and mem_culprit is not None
            and finding.container_name == mem_culprit
        ):
            continue
        kept.append(finding)
    return kept

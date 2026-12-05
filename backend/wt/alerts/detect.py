"""Pure resource anomaly detection: hard caps, rolling median + MAD, hysteresis."""

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from wt.alerts.presets import PresetRules
from wt.db.models import AlertKind, AlertTrigger, Severity

# Minimum 1-minute samples (6 hours) before statistical baselines activate.
BASELINE_MIN_SAMPLES = 360
# Shorter warm-up (1 hour) for rapid memory rise and single-container baselines.
SHORT_BASELINE_MIN_SAMPLES = 60
# Exclude the newest 15 minutes from the baseline so a spike cannot mask itself.
BASELINE_EXCLUDE_MINUTES = 15
# 6-hour lookback for sharp VM memory rise detection.
MEM_RISE_WINDOW_MINUTES = 360
# Scale factor that converts MAD to a robust standard deviation estimate.
MAD_SCALE = 1.4826

MIN_SIGMA_CPU = 2.0
MIN_SIGMA_LOAD = 0.15
MIN_SIGMA_CORES = 0.05

DISK_CRITICAL_PERCENT = 90.0
SWAP_CRITICAL_PERCENT = 80.0
ANOMALY_RECOVERY_FACTOR = 0.5


@dataclass(frozen=True)
class Baseline:
    """Robust rolling baseline (median and scaled MAD)."""

    median: float
    sigma: float


@dataclass(frozen=True)
class VmPoint:
    """One 1-minute VM sample converted to percentages and load-per-core."""

    cpu_percent: float | None
    mem_percent: float
    load_ratio: float | None
    disk_percent: float
    swap_percent: float | None


@dataclass(frozen=True)
class SignalFinding:
    """A triggered alert rule ready for attribution and deduplication."""

    alert_key: str
    kind: AlertKind
    severity: Severity
    trigger: AlertTrigger
    current: float
    baseline: float | None
    cap: float
    duration_minutes: int
    container_name: str | None = None


@dataclass(frozen=True)
class SignalEval:
    """Outcome of evaluating one signal over its history window."""

    triggered: SignalFinding | None
    recovered: bool


def robust_baseline(
    values: Sequence[float],
    min_sigma: float,
    min_samples: int = BASELINE_MIN_SAMPLES,
) -> Baseline | None:
    """Compute median and scaled MAD when at least `min_samples` values exist."""
    if len(values) < min_samples:
        return None
    med = float(median(values))
    mad = float(median(abs(value - med) for value in values))
    return Baseline(median=med, sigma=max(MAD_SCALE * mad, min_sigma))


def _tail(values: Sequence[float | None], count: int) -> list[float] | None:
    """Return the last `count` values when all of them exist and are not None."""
    if len(values) < count:
        return None
    window = values[-count:]
    if any(value is None for value in window):
        return None
    return [float(value) for value in window if value is not None]


def _baseline_slice(
    values: Sequence[float | None],
    min_sigma: float,
    min_samples: int = BASELINE_MIN_SAMPLES,
    max_window: int | None = None,
) -> Baseline | None:
    """Compute baseline excluding the newest `BASELINE_EXCLUDE_MINUTES` samples."""
    earlier = values[:-BASELINE_EXCLUDE_MINUTES]
    if max_window is not None:
        earlier = earlier[-max_window:]
    known = [value for value in earlier if value is not None]
    return robust_baseline(known, min_sigma=min_sigma, min_samples=min_samples)


def _eval_cap_and_anomaly(
    *,
    alert_key: str,
    kind: AlertKind,
    values: Sequence[float | None],
    cap: float,
    recover: float,
    floor: float,
    min_sigma: float,
    rules: PresetRules,
) -> SignalEval:
    base = _baseline_slice(values, min_sigma=min_sigma)
    trig_tail = _tail(values, rules.trigger_minutes)
    finding: SignalFinding | None = None
    if trig_tail is not None:
        latest = trig_tail[-1]
        if all(value >= cap for value in trig_tail):
            finding = SignalFinding(
                alert_key=alert_key,
                kind=kind,
                severity=Severity.CRITICAL,
                trigger=AlertTrigger.THRESHOLD,
                current=latest,
                baseline=base.median if base is not None else None,
                cap=cap,
                duration_minutes=rules.trigger_minutes,
            )
        elif base is not None:
            anom_bound = base.median + rules.z_threshold * base.sigma
            if all(value >= floor and value >= anom_bound for value in trig_tail):
                finding = SignalFinding(
                    alert_key=alert_key,
                    kind=kind,
                    severity=Severity.NORMAL,
                    trigger=AlertTrigger.ANOMALY,
                    current=latest,
                    baseline=base.median,
                    cap=cap,
                    duration_minutes=rules.trigger_minutes,
                )

    rec_tail = _tail(values, rules.recovery_minutes)
    recovered = False
    if rec_tail is not None and all(value < recover for value in rec_tail):
        if base is None:
            recovered = True
        else:
            rec_bound = (
                base.median + ANOMALY_RECOVERY_FACTOR * rules.z_threshold * base.sigma
            )
            recovered = all(value < floor or value < rec_bound for value in rec_tail)
    return SignalEval(triggered=finding, recovered=recovered)


def eval_vm_cpu(points: Sequence[VmPoint], rules: PresetRules) -> SignalEval:
    """Evaluate VM CPU % against hard cap and 24-hour robust baseline."""
    return _eval_cap_and_anomaly(
        alert_key="vm:cpu",
        kind=AlertKind.VM_CPU,
        values=[point.cpu_percent for point in points],
        cap=rules.vm_cpu_cap,
        recover=rules.vm_cpu_recover,
        floor=rules.vm_cpu_floor,
        min_sigma=MIN_SIGMA_CPU,
        rules=rules,
    )


def eval_vm_load(points: Sequence[VmPoint], rules: PresetRules) -> SignalEval:
    """Evaluate VM load_5 / cores against hard cap and 24-hour robust baseline."""
    return _eval_cap_and_anomaly(
        alert_key="vm:load",
        kind=AlertKind.VM_LOAD,
        values=[point.load_ratio for point in points],
        cap=rules.vm_load_cap,
        recover=rules.vm_load_recover,
        floor=rules.vm_load_floor,
        min_sigma=MIN_SIGMA_LOAD,
        rules=rules,
    )


def eval_vm_memory(points: Sequence[VmPoint], rules: PresetRules) -> SignalEval:
    """Evaluate VM Memory % against hard cap and sharp rise above 6-hour median."""
    values: list[float | None] = [point.mem_percent for point in points]
    base = _baseline_slice(
        values,
        min_sigma=1.0,
        min_samples=SHORT_BASELINE_MIN_SAMPLES,
        max_window=MEM_RISE_WINDOW_MINUTES,
    )
    trig_tail = _tail(values, rules.trigger_minutes)
    finding: SignalFinding | None = None
    if trig_tail is not None:
        latest = trig_tail[-1]
        if all(value >= rules.vm_mem_cap for value in trig_tail):
            finding = SignalFinding(
                alert_key="vm:memory",
                kind=AlertKind.VM_MEMORY,
                severity=Severity.CRITICAL,
                trigger=AlertTrigger.THRESHOLD,
                current=latest,
                baseline=base.median if base is not None else None,
                cap=rules.vm_mem_cap,
                duration_minutes=rules.trigger_minutes,
            )
        elif base is not None:
            rise_bound = base.median + rules.vm_mem_rise_delta
            if all(
                value >= rules.vm_mem_rise_floor and value >= rise_bound
                for value in trig_tail
            ):
                finding = SignalFinding(
                    alert_key="vm:memory",
                    kind=AlertKind.VM_MEMORY,
                    severity=Severity.NORMAL,
                    trigger=AlertTrigger.ANOMALY,
                    current=latest,
                    baseline=base.median,
                    cap=rules.vm_mem_cap,
                    duration_minutes=rules.trigger_minutes,
                )

    rec_tail = _tail(values, rules.recovery_minutes)
    recovered = False
    if rec_tail is not None and all(value < rules.vm_mem_recover for value in rec_tail):
        if base is None:
            recovered = True
        else:
            rec_bound = base.median + ANOMALY_RECOVERY_FACTOR * rules.vm_mem_rise_delta
            recovered = all(
                value < rules.vm_mem_rise_floor or value < rec_bound
                for value in rec_tail
            )
    return SignalEval(triggered=finding, recovered=recovered)


def eval_vm_disk(points: Sequence[VmPoint], rules: PresetRules) -> SignalEval:
    """Evaluate VM disk space % against hard cap (1-minute immediate check)."""
    if not points:
        return SignalEval(triggered=None, recovered=False)
    latest = points[-1].disk_percent
    if latest >= rules.vm_disk_cap:
        severity = (
            Severity.CRITICAL if latest >= DISK_CRITICAL_PERCENT else Severity.NORMAL
        )
        return SignalEval(
            triggered=SignalFinding(
                alert_key="vm:disk",
                kind=AlertKind.VM_DISK,
                severity=severity,
                trigger=AlertTrigger.THRESHOLD,
                current=latest,
                baseline=None,
                cap=rules.vm_disk_cap,
                duration_minutes=1,
            ),
            recovered=False,
        )
    return SignalEval(triggered=None, recovered=latest < rules.vm_disk_recover)


def eval_vm_swap(points: Sequence[VmPoint], rules: PresetRules) -> SignalEval:
    """Evaluate VM swap % when swap is configured on the VM."""
    values = [point.swap_percent for point in points]
    if not values or values[-1] is None:
        return SignalEval(triggered=None, recovered=True)
    trig_tail = _tail(values, rules.trigger_minutes)
    finding: SignalFinding | None = None
    if trig_tail is not None and all(value >= rules.vm_swap_cap for value in trig_tail):
        latest = trig_tail[-1]
        severity = (
            Severity.CRITICAL if latest >= SWAP_CRITICAL_PERCENT else Severity.NORMAL
        )
        finding = SignalFinding(
            alert_key="vm:swap",
            kind=AlertKind.VM_SWAP,
            severity=severity,
            trigger=AlertTrigger.THRESHOLD,
            current=latest,
            baseline=None,
            cap=rules.vm_swap_cap,
            duration_minutes=rules.trigger_minutes,
        )
    rec_tail = _tail(values, rules.recovery_minutes)
    recovered = rec_tail is not None and all(
        value < rules.vm_swap_recover for value in rec_tail
    )
    return SignalEval(triggered=finding, recovered=recovered)


def eval_container_cpu(
    name: str, cores_series: Sequence[float | None], rules: PresetRules
) -> SignalEval:
    """Evaluate single-container runaway CPU (cores used) against baseline or 2x cap."""
    base = _baseline_slice(
        cores_series,
        min_sigma=MIN_SIGMA_CORES,
        min_samples=SHORT_BASELINE_MIN_SAMPLES,
    )
    trig_tail = _tail(cores_series, rules.container_cpu_minutes)
    finding: SignalFinding | None = None
    if trig_tail is not None and all(
        value >= rules.container_cpu_cores for value in trig_tail
    ):
        latest = trig_tail[-1]
        if base is not None:
            anom_bound = base.median + rules.z_threshold * base.sigma
            if all(value >= anom_bound for value in trig_tail):
                finding = SignalFinding(
                    alert_key=f"container:cpu:{name}",
                    kind=AlertKind.CONTAINER_CPU,
                    severity=Severity.NORMAL,
                    trigger=AlertTrigger.ANOMALY,
                    current=latest,
                    baseline=base.median,
                    cap=rules.container_cpu_cores,
                    duration_minutes=rules.container_cpu_minutes,
                    container_name=name,
                )
        elif all(value >= rules.container_cpu_cores * 2.0 for value in trig_tail):
            finding = SignalFinding(
                alert_key=f"container:cpu:{name}",
                kind=AlertKind.CONTAINER_CPU,
                severity=Severity.NORMAL,
                trigger=AlertTrigger.THRESHOLD,
                current=latest,
                baseline=None,
                cap=rules.container_cpu_cores * 2.0,
                duration_minutes=rules.container_cpu_minutes,
                container_name=name,
            )
    rec_tail = _tail(cores_series, rules.recovery_minutes)
    recovered = rec_tail is not None and all(
        value < rules.container_cpu_cores * 0.7 for value in rec_tail
    )
    return SignalEval(triggered=finding, recovered=recovered)


def eval_container_memory(
    name: str, mem_pct_series: Sequence[float | None], rules: PresetRules
) -> SignalEval:
    """Evaluate container memory % against an explicit container memory limit."""
    if not mem_pct_series or mem_pct_series[-1] is None:
        return SignalEval(triggered=None, recovered=True)
    trig_tail = _tail(mem_pct_series, rules.container_mem_minutes)
    finding: SignalFinding | None = None
    if trig_tail is not None and all(
        value >= rules.container_mem_cap for value in trig_tail
    ):
        finding = SignalFinding(
            alert_key=f"container:memory:{name}",
            kind=AlertKind.CONTAINER_MEMORY,
            severity=Severity.CRITICAL,
            trigger=AlertTrigger.THRESHOLD,
            current=trig_tail[-1],
            baseline=None,
            cap=rules.container_mem_cap,
            duration_minutes=rules.container_mem_minutes,
            container_name=name,
        )
    rec_tail = _tail(mem_pct_series, rules.recovery_minutes)
    recovered = rec_tail is not None and all(
        value < rules.container_mem_recover for value in rec_tail
    )
    return SignalEval(triggered=finding, recovered=recovered)

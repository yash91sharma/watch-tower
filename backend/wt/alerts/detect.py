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
MIN_SIGMA_MEMORY = 1.0

DISK_CRITICAL_PERCENT = 90.0
# An open disk alert sends one more message when the disk reaches each of these levels.
DISK_LEVELS = (DISK_CRITICAL_PERCENT, 95.0)
SWAP_CRITICAL_PERCENT = 80.0
ANOMALY_RECOVERY_FACTOR = 0.5
# Container CPU with no baseline yet: alert only at this many times the cores limit.
NO_BASELINE_CPU_FACTOR = 2.0
# Container CPU recovers below this part of the cores limit.
CPU_RECOVERY_FACTOR = 0.7


@dataclass(frozen=True)
class Baseline:
    """Robust rolling baseline (median and scaled MAD)."""

    median: float
    sigma: float


@dataclass(frozen=True)
class VmPoint:
    """One 1-minute VM sample converted to percentages and load-per-core.

    All None: a gap in the rows (GAP_POINT). No alert window goes across it.
    """

    cpu_percent: float | None
    mem_percent: float | None
    load_ratio: float | None
    disk_percent: float | None
    swap_percent: float | None


GAP_POINT = VmPoint(None, None, None, None, None)


def alert_key(kind: AlertKind, container: str | None = None) -> str:
    """The key of one alert signal: "vm:cpu", or "container:cpu:<name>".

    The DB stores it (`ResourceAlert.alert_key`), so the format must not change.
    """
    scope, _, signal = kind.value.partition("_")
    key = f"{scope}:{signal}"
    return key if container is None else f"{key}:{container}"


@dataclass(frozen=True)
class SignalFinding:
    """A triggered alert rule ready for attribution and deduplication."""

    kind: AlertKind
    severity: Severity
    trigger: AlertTrigger
    current: float
    baseline: float | None
    cap: float
    duration_minutes: int
    container_name: str | None = None

    @property
    def alert_key(self) -> str:
        return alert_key(self.kind, self.container_name)


@dataclass(frozen=True)
class SignalEval:
    """Outcome of evaluating one signal over its history window."""

    triggered: SignalFinding | None
    recovered: bool


def robust_baseline(
    values: Sequence[float],
    min_sigma: float,
    min_samples: int = BASELINE_MIN_SAMPLES,
    *,
    need_sigma: bool = True,
) -> Baseline | None:
    """Compute median and scaled MAD when at least `min_samples` values exist."""
    if len(values) < min_samples:
        return None
    med = float(median(values))
    sigma = (
        max(MAD_SCALE * float(median(abs(value - med) for value in values)), min_sigma)
        if need_sigma
        else min_sigma
    )
    return Baseline(median=med, sigma=sigma)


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
    *,
    need_sigma: bool = True,
) -> Baseline | None:
    """Compute baseline excluding the newest `BASELINE_EXCLUDE_MINUTES` samples."""
    earlier = values[:-BASELINE_EXCLUDE_MINUTES]
    if max_window is not None:
        earlier = earlier[-max_window:]
    known = [value for value in earlier if value is not None]
    return robust_baseline(
        known, min_sigma=min_sigma, min_samples=min_samples, need_sigma=need_sigma
    )


def _eval_cap_and_anomaly(
    *,
    kind: AlertKind,
    values: Sequence[float | None],
    cap: float,
    recover: float,
    floor: float,
    min_sigma: float,
    rules: PresetRules,
    min_samples: int = BASELINE_MIN_SAMPLES,
    max_window: int | None = None,
    rise: float | None = None,
) -> SignalEval:
    """CRITICAL above cap, or NORMAL above floor and baseline (`rise` or z sigmas)."""
    trig_tail = _tail(values, rules.trigger_minutes)
    rec_tail = _tail(values, rules.recovery_minutes)
    cap_hit = trig_tail is not None and all(v >= cap for v in trig_tail)
    floor_hit = trig_tail is not None and all(v >= floor for v in trig_tail)
    rec_below = rec_tail is not None and all(v < recover for v in rec_tail)
    rec_needs_base = rec_below and any(v >= floor for v in rec_tail or ())

    base = (
        _baseline_slice(
            values, min_sigma, min_samples, max_window, need_sigma=rise is None
        )
        if cap_hit or floor_hit or rec_needs_base
        else None
    )
    margin = (
        0.0
        if base is None
        else (rules.z_threshold * base.sigma if rise is None else rise)
    )
    anomaly = (
        trig_tail is not None
        and floor_hit
        and base is not None
        and all(v >= base.median + margin for v in trig_tail)
    )
    finding: SignalFinding | None = None
    if trig_tail is not None and (cap_hit or anomaly):
        finding = SignalFinding(
            kind=kind,
            severity=Severity.CRITICAL if cap_hit else Severity.NORMAL,
            trigger=AlertTrigger.THRESHOLD if cap_hit else AlertTrigger.ANOMALY,
            current=trig_tail[-1],
            baseline=base.median if base is not None else None,
            cap=cap,
            duration_minutes=rules.trigger_minutes,
        )
    recovered = rec_below and (
        not rec_needs_base
        or base is None
        or all(
            v < floor or v < base.median + ANOMALY_RECOVERY_FACTOR * margin
            for v in rec_tail or ()
        )
    )
    return SignalEval(finding, recovered)


def eval_vm_cpu(points: Sequence[VmPoint], rules: PresetRules) -> SignalEval:
    """Evaluate VM CPU % against hard cap and 24-hour robust baseline."""
    return _eval_cap_and_anomaly(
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
    return _eval_cap_and_anomaly(
        kind=AlertKind.VM_MEMORY,
        values=[point.mem_percent for point in points],
        cap=rules.vm_mem_cap,
        recover=rules.vm_mem_recover,
        floor=rules.vm_mem_rise_floor,
        min_sigma=MIN_SIGMA_MEMORY,
        rules=rules,
        min_samples=SHORT_BASELINE_MIN_SAMPLES,
        max_window=MEM_RISE_WINDOW_MINUTES,
        rise=rules.vm_mem_rise_delta,
    )


def eval_vm_disk(points: Sequence[VmPoint], rules: PresetRules) -> SignalEval:
    """Evaluate VM disk space % against hard cap (1-minute immediate check)."""
    latest = points[-1].disk_percent if points else None
    if latest is None:
        return SignalEval(triggered=None, recovered=False)
    if latest >= rules.vm_disk_cap:
        severity = (
            Severity.CRITICAL if latest >= DISK_CRITICAL_PERCENT else Severity.NORMAL
        )
        return SignalEval(
            triggered=SignalFinding(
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


def disk_level_reached(points: Sequence[VmPoint], rules: PresetRules) -> bool:
    """True if the newest value is the first one at or above a level of `DISK_LEVELS` since
    the disk was last below the recovery limit.
    """
    latest = points[-1].disk_percent if points else None
    if latest is None:
        return False
    peak = 0.0
    for point in reversed(points[:-1]):
        if point.disk_percent is None:
            continue
        if point.disk_percent < rules.vm_disk_recover:
            break
        peak = max(peak, point.disk_percent)
    return any(peak < level <= latest for level in DISK_LEVELS)


def _eval_threshold(
    *,
    kind: AlertKind,
    values: Sequence[float | None],
    cap: float,
    recover: float,
    trigger_minutes: int,
    recovery_minutes: int,
    critical_at: float,
    container_name: str | None = None,
) -> SignalEval:
    """Evaluate a threshold-only signal with hysteresis. None latest value recovers."""
    if not values or values[-1] is None:
        return SignalEval(triggered=None, recovered=True)
    trig_tail = _tail(values, trigger_minutes)
    finding: SignalFinding | None = None
    if trig_tail is not None and all(value >= cap for value in trig_tail):
        latest = trig_tail[-1]
        finding = SignalFinding(
            kind=kind,
            severity=Severity.CRITICAL if latest >= critical_at else Severity.NORMAL,
            trigger=AlertTrigger.THRESHOLD,
            current=latest,
            baseline=None,
            cap=cap,
            duration_minutes=trigger_minutes,
            container_name=container_name,
        )
    rec_tail = _tail(values, recovery_minutes)
    recovered = rec_tail is not None and all(value < recover for value in rec_tail)
    return SignalEval(triggered=finding, recovered=recovered)


def eval_vm_swap(points: Sequence[VmPoint], rules: PresetRules) -> SignalEval:
    """Evaluate VM swap % when swap is configured on the VM."""
    window = max(rules.trigger_minutes, rules.recovery_minutes)
    return _eval_threshold(
        kind=AlertKind.VM_SWAP,
        values=[point.swap_percent for point in points[-window:]],
        cap=rules.vm_swap_cap,
        recover=rules.vm_swap_recover,
        trigger_minutes=rules.trigger_minutes,
        recovery_minutes=rules.recovery_minutes,
        critical_at=SWAP_CRITICAL_PERCENT,
    )


def tail_above_cpu_limit(
    cores_series: Sequence[float | None], rules: PresetRules
) -> list[float] | None:
    """The alert window of a container, if all its values are at or above the CPU limit.
    Only then the CPU alert needs the baseline (the rows of the day).
    """
    tail = _tail(cores_series, rules.container_cpu_minutes)
    if tail is None or any(value < rules.container_cpu_cores for value in tail):
        return None
    return tail


def eval_container_cpu(
    name: str, cores_series: Sequence[float | None], rules: PresetRules
) -> SignalEval:
    """Evaluate single-container runaway CPU (cores used) against baseline or 2x cap."""
    cap = rules.container_cpu_cores
    trig_tail = tail_above_cpu_limit(cores_series, rules)
    finding: SignalFinding | None = None
    if trig_tail is not None:
        base = _baseline_slice(
            cores_series,
            min_sigma=MIN_SIGMA_CORES,
            min_samples=SHORT_BASELINE_MIN_SAMPLES,
        )
        if base is not None:
            limit = base.median + rules.z_threshold * base.sigma
        else:
            limit = cap * NO_BASELINE_CPU_FACTOR
        if all(value >= limit for value in trig_tail):
            finding = SignalFinding(
                kind=AlertKind.CONTAINER_CPU,
                severity=Severity.NORMAL,
                trigger=AlertTrigger.THRESHOLD
                if base is None
                else AlertTrigger.ANOMALY,
                current=trig_tail[-1],
                baseline=None if base is None else base.median,
                cap=limit if base is None else cap,
                duration_minutes=rules.container_cpu_minutes,
                container_name=name,
            )
    rec_tail = _tail(cores_series, rules.recovery_minutes)
    recovered = rec_tail is not None and all(
        value < cap * CPU_RECOVERY_FACTOR for value in rec_tail
    )
    return SignalEval(triggered=finding, recovered=recovered)


def eval_container_memory(
    name: str, mem_pct_series: Sequence[float | None], rules: PresetRules
) -> SignalEval:
    """Evaluate container memory % against an explicit container memory limit."""
    return _eval_threshold(
        kind=AlertKind.CONTAINER_MEMORY,
        values=mem_pct_series,
        cap=rules.container_mem_cap,
        recover=rules.container_mem_recover,
        trigger_minutes=rules.container_mem_minutes,
        recovery_minutes=rules.recovery_minutes,
        critical_at=rules.container_mem_cap,
        container_name=name,
    )

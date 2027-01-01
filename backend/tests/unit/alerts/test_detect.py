"""Unit and property tests for wt.alerts.detect."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from wt.alerts.detect import (
    BASELINE_EXCLUDE_MINUTES,
    BASELINE_MIN_SAMPLES,
    GAP_POINT,
    SignalFinding,
    VmPoint,
    alert_key,
    disk_level_reached,
    eval_container_cpu,
    eval_container_memory,
    eval_vm_cpu,
    eval_vm_disk,
    eval_vm_load,
    eval_vm_memory,
    eval_vm_swap,
    robust_baseline,
)
from wt.alerts.presets import PRESET_RULES
from wt.db.models import AlertKind, AlertTrigger, Severity

MED = PRESET_RULES["medium"]


def _vm(
    cpu: float | None = 10.0,
    mem: float = 40.0,
    load: float | None = 0.2,
    disk: float = 30.0,
    swap: float | None = None,
) -> VmPoint:
    return VmPoint(
        cpu_percent=cpu,
        mem_percent=mem,
        load_ratio=load,
        disk_percent=disk,
        swap_percent=swap,
    )


def test_robust_baseline_needs_min_samples_and_uses_min_sigma() -> None:
    assert robust_baseline([5.0] * (BASELINE_MIN_SAMPLES - 1), min_sigma=2.0) is None
    # Constant idle series: MAD is 0, so sigma clamps to min_sigma.
    base = robust_baseline([5.0] * BASELINE_MIN_SAMPLES, min_sigma=2.0)
    assert base is not None
    assert base.median == 5.0
    assert base.sigma == 2.0


def test_robust_baseline_ignores_single_outlier() -> None:
    values = [10.0] * 200 + [12.0] * 159 + [100.0]
    base = robust_baseline(values, min_sigma=1.0)
    assert base is not None
    assert base.median == 10.0
    assert base.sigma < 3.0


@given(
    st.lists(
        st.floats(
            min_value=0.0, max_value=100.0, allow_nan=False, allow_infinity=False
        ),
        min_size=10,
        max_size=40,
    )
)
def test_robust_baseline_sigma_never_below_floor(values: list[float]) -> None:
    base = robust_baseline(values, min_sigma=2.5, min_samples=10)
    assert base is not None
    assert base.sigma >= 2.5


def test_vm_cpu_hard_cap_and_hysteresis() -> None:
    # Fewer than trigger_minutes (5) does not trigger.
    short = [_vm(cpu=90.0)] * 4
    assert eval_vm_cpu(short, MED).triggered is None

    # 5 consecutive minutes >= 85% triggers critical threshold.
    sustained = [_vm(cpu=88.0)] * 5
    ev = eval_vm_cpu(sustained, MED)
    assert ev.triggered is not None
    assert ev.triggered.alert_key == "vm:cpu"
    assert ev.triggered.kind is AlertKind.VM_CPU
    assert ev.triggered.trigger is AlertTrigger.THRESHOLD
    assert ev.triggered.severity is Severity.CRITICAL
    assert ev.recovered is False

    # Between recover (70) and cap (85): neither triggers nor recovers.
    mid = [_vm(cpu=75.0)] * 5
    ev_mid = eval_vm_cpu(mid, MED)
    assert ev_mid.triggered is None
    assert ev_mid.recovered is False

    # Below 70 for 3 minutes: recovers.
    low = [_vm(cpu=65.0)] * 3
    assert eval_vm_cpu(low, MED).recovered is True

    # Missing CPU values do not trigger or recover.
    assert eval_vm_cpu([_vm(cpu=None)] * 5, MED).triggered is None
    assert eval_vm_cpu([_vm(cpu=None)] * 3, MED).recovered is False


def test_vm_cpu_statistical_anomaly_respects_floor_and_exclusion() -> None:
    # 6 h + 15 m idle at 5%, then 15 min ramp (excluded from baseline).
    history = [_vm(cpu=5.0)] * (BASELINE_MIN_SAMPLES + BASELINE_EXCLUDE_MINUTES)
    ramp = [_vm(cpu=45.0)] * BASELINE_EXCLUDE_MINUTES
    ev = eval_vm_cpu(history + ramp, MED)
    assert ev.triggered is not None
    assert ev.triggered.trigger is AlertTrigger.ANOMALY
    assert ev.triggered.severity is Severity.NORMAL
    assert ev.triggered.baseline == 5.0

    # Below floor (30% on medium) does not trigger even if far above 5% baseline.
    small_jump = history + [_vm(cpu=25.0)] * BASELINE_EXCLUDE_MINUTES
    assert eval_vm_cpu(small_jump, MED).triggered is None
    # Below floor also counts as recovered.
    assert eval_vm_cpu(small_jump, MED).recovered is True

    # Still elevated above anomaly recovery band (5 + 0.5*4.5*2 = 9.5) and above floor -> not recovered.
    elevated = history + [_vm(cpu=31.0)] * 3
    assert eval_vm_cpu(elevated, MED).recovered is False


def test_vm_memory_cap_sharp_rise_and_recovery() -> None:
    # Too short to trigger, enough to recover without baseline.
    assert eval_vm_memory([_vm(mem=40.0)] * 3, MED).recovered is True
    assert eval_vm_memory([_vm(mem=40.0)] * 2, MED).recovered is False
    assert eval_vm_memory([_vm(mem=50.0)] * 5, MED).triggered is None

    # Hard cap.
    ev = eval_vm_memory([_vm(mem=87.0)] * 5, MED)
    assert ev.triggered is not None
    assert ev.triggered.trigger is AlertTrigger.THRESHOLD
    assert ev.triggered.severity is Severity.CRITICAL

    # Sharp rise (+20% above 6 h median and >= 60% floor).
    steady = [_vm(mem=35.0)] * 80
    jump = [_vm(mem=62.0)] * BASELINE_EXCLUDE_MINUTES
    ev_rise = eval_vm_memory(steady + jump, MED)
    assert ev_rise.triggered is not None
    assert ev_rise.triggered.trigger is AlertTrigger.ANOMALY
    assert ev_rise.triggered.severity is Severity.NORMAL

    # Below rise delta does not trigger.
    mild = steady + [_vm(mem=50.0)] * BASELINE_EXCLUDE_MINUTES
    assert eval_vm_memory(mild, MED).triggered is None

    # Drop back below floor -> recovers.
    drop = steady + [_vm(mem=50.0)] * 3
    assert eval_vm_memory(drop, MED).recovered is True

    # Still elevated above rise recovery band and above floor -> not recovered.
    still_high = steady + [_vm(mem=61.0)] * 3
    assert eval_vm_memory(still_high, MED).recovered is False


def test_vm_load_cap_anomaly_and_recovery() -> None:
    assert eval_vm_load([_vm(load=None)] * 5, MED).triggered is None
    ev = eval_vm_load([_vm(load=1.6)] * 5, MED)
    assert ev.triggered is not None
    assert ev.triggered.kind is AlertKind.VM_LOAD
    assert ev.triggered.severity is Severity.CRITICAL

    history = [_vm(load=0.2)] * BASELINE_MIN_SAMPLES
    spike = [_vm(load=1.1)] * BASELINE_EXCLUDE_MINUTES
    ev_anom = eval_vm_load(history + spike, MED)
    assert ev_anom.triggered is not None
    assert ev_anom.triggered.trigger is AlertTrigger.ANOMALY
    assert ev_anom.triggered.severity is Severity.NORMAL

    assert eval_vm_load([_vm(load=0.5)] * 3, MED).recovered is True


def test_vm_disk_normal_critical_and_recovery() -> None:
    assert eval_vm_disk([], MED).triggered is None
    assert eval_vm_disk([], MED).recovered is False

    ev_warn = eval_vm_disk([_vm(disk=86.0)], MED)
    assert ev_warn.triggered is not None
    assert ev_warn.triggered.severity is Severity.NORMAL

    ev_crit = eval_vm_disk([_vm(disk=91.0)], MED)
    assert ev_crit.triggered is not None
    assert ev_crit.triggered.severity is Severity.CRITICAL

    assert eval_vm_disk([_vm(disk=82.0)], MED).recovered is False
    assert eval_vm_disk([_vm(disk=79.0)], MED).recovered is True


@pytest.mark.parametrize(
    ("disk", "reached"),
    [
        ([], False),
        ([86.0, 89.9], False),
        ([86.0, 90.0], True),
        ([86.0, 91.0, 92.0], False),
        ([86.0, 91.0, 95.0], True),
        ([86.0, 96.0], True),
        ([96.0, 99.0], False),
        # Up and down at a level gives no second message.
        ([86.0, 90.5, 89.5, 90.5], False),
        # After a recovery (below 80%), each level counts again.
        ([96.0, 79.0, 86.0, 91.0], True),
        # The first value after a stop of WT.
        ([91.0], True),
        # A gap in the rows.
        ([91.0, None, 92.0], False),
        ([86.0, None, 91.0], True),
        ([86.0, None], False),
    ],
)
def test_vm_disk_reaches_a_level(disk: list[float | None], reached: bool) -> None:
    points = [GAP_POINT if value is None else _vm(disk=value) for value in disk]

    assert disk_level_reached(points, MED) is reached


def test_vm_swap_cap_critical_and_recovery() -> None:
    # No swap configured -> recovers (clears any old alert), never triggers.
    no_swap = eval_vm_swap([_vm(swap=None)] * 5, MED)
    assert no_swap.triggered is None
    assert no_swap.recovered is True

    ev_warn = eval_vm_swap([_vm(swap=65.0)] * 5, MED)
    assert ev_warn.triggered is not None
    assert ev_warn.triggered.severity is Severity.NORMAL

    ev_crit = eval_vm_swap([_vm(swap=82.0)] * 5, MED)
    assert ev_crit.triggered is not None
    assert ev_crit.triggered.severity is Severity.CRITICAL

    assert eval_vm_swap([_vm(swap=35.0)] * 3, MED).recovered is True


def test_container_cpu_with_and_without_baseline() -> None:
    # With 1 h idle baseline, 1.0 core for 10 min triggers anomaly.
    history = [0.05] * 70 + [1.1] * BASELINE_EXCLUDE_MINUTES
    ev = eval_container_cpu("worker", history, MED)
    assert ev.triggered is not None
    assert ev.triggered.alert_key == "container:cpu:worker"
    assert ev.triggered.container_name == "worker"
    assert ev.triggered.trigger is AlertTrigger.ANOMALY

    # Container normally busy at 1.1 cores does not trigger.
    always_busy = [1.1] * (70 + BASELINE_EXCLUDE_MINUTES)
    assert eval_container_cpu("worker", always_busy, MED).triggered is None

    # No baseline yet: 1.1 cores does not trigger, 2.1 cores (>= 2x cap) triggers threshold.
    assert eval_container_cpu("worker", [1.1] * 10, MED).triggered is None
    ev_cold = eval_container_cpu("worker", [2.1] * 10, MED)
    assert ev_cold.triggered is not None
    assert ev_cold.triggered.trigger is AlertTrigger.THRESHOLD

    # Missing values or recovery.
    assert eval_container_cpu("worker", [None] * 10, MED).triggered is None
    assert eval_container_cpu("worker", [0.4] * 3, MED).recovered is True


def test_container_memory_near_limit() -> None:
    # None means no explicit mem_limit smaller than VM RAM.
    ev_none = eval_container_memory("wt", [None] * 3, MED)
    assert ev_none.triggered is None
    assert ev_none.recovered is True

    ev_hit = eval_container_memory("wt", [88.0] * 3, MED)
    assert ev_hit.triggered is not None
    assert ev_hit.triggered.alert_key == "container:memory:wt"
    assert ev_hit.triggered.severity is Severity.CRITICAL

    assert eval_container_memory("wt", [70.0] * 3, MED).recovered is True
    assert eval_container_memory("wt", [80.0] * 3, MED).recovered is False


@pytest.mark.parametrize(
    ("kind", "container", "key"),
    [
        (AlertKind.VM_CPU, None, "vm:cpu"),
        (AlertKind.VM_MEMORY, None, "vm:memory"),
        (AlertKind.VM_LOAD, None, "vm:load"),
        (AlertKind.VM_DISK, None, "vm:disk"),
        (AlertKind.VM_SWAP, None, "vm:swap"),
        (AlertKind.CONTAINER_CPU, "db", "container:cpu:db"),
        (AlertKind.CONTAINER_MEMORY, "db", "container:memory:db"),
    ],
)
def test_alert_key_keeps_the_format_in_the_db(
    kind: AlertKind, container: str | None, key: str
) -> None:
    assert alert_key(kind, container) == key


def test_a_finding_gives_the_alert_key_of_its_kind_and_container() -> None:
    finding = SignalFinding(
        kind=AlertKind.CONTAINER_MEMORY,
        severity=Severity.NORMAL,
        trigger=AlertTrigger.ANOMALY,
        current=1.0,
        baseline=None,
        cap=1.0,
        duration_minutes=5,
        container_name="db",
    )

    assert finding.alert_key == "container:memory:db"

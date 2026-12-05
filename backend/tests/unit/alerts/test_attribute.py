"""Unit tests for wt.alerts.attribute."""

from wt.alerts.attribute import (
    ContainerMetricsWindow,
    attribute_finding,
    deduplicate_findings,
)
from wt.alerts.detect import SignalFinding
from wt.db.models import AlertKind, AlertTrigger, Severity

GIB = 1024**3


def _finding(
    kind: AlertKind,
    alert_key: str,
    current: float,
    cap: float = 85.0,
    baseline: float | None = None,
    trigger: AlertTrigger = AlertTrigger.THRESHOLD,
    severity: Severity = Severity.CRITICAL,
    container_name: str | None = None,
) -> SignalFinding:
    return SignalFinding(
        alert_key=alert_key,
        kind=kind,
        severity=severity,
        trigger=trigger,
        current=current,
        baseline=baseline,
        cap=cap,
        duration_minutes=5,
        container_name=container_name,
    )


def _container(
    name: str,
    app: str,
    cpu: float | None = 0.0,
    mem: int = 0,
    mem_growth: int = 0,
    disk_io: float = 0.0,
) -> ContainerMetricsWindow:
    return ContainerMetricsWindow(
        name=name,
        app_label=app,
        cpu_percent=cpu,
        cpu_baseline=2.0,
        mem_bytes=mem,
        mem_growth_bytes=mem_growth,
        disk_io_bps=disk_io,
    )


def test_vm_cpu_attributes_top_app_and_container() -> None:
    finding = _finding(
        AlertKind.VM_CPU,
        "vm:cpu",
        78.0,
        baseline=6.0,
        trigger=AlertTrigger.ANOMALY,
        severity=Severity.NORMAL,
    )
    containers = [
        _container("immich_ml", "immich", cpu=64.0),
        _container("immich_server", "immich", cpu=4.0),
        _container("jellyfin", "media", cpu=8.0),
    ]

    result = attribute_finding(
        finding, containers, vm_cpu=78.0, vm_mem_bytes=4 * GIB, vm_mem_total=8 * GIB
    )

    assert result.top_app == "immich"
    assert result.top_container == "immich_ml"
    assert result.title == "VM CPU spike"
    assert "immich" in result.detail
    assert "baseline 6%" in result.detail
    assert "immich_ml" in result.fallback_message


def test_vm_cpu_attributes_vm_overhead_when_untracked_dominates() -> None:
    finding = _finding(AlertKind.VM_CPU, "vm:cpu", 90.0)
    containers = [_container("web", "web", cpu=5.0)]

    result = attribute_finding(
        finding, containers, vm_cpu=90.0, vm_mem_bytes=2 * GIB, vm_mem_total=8 * GIB
    )

    assert result.top_app == "VM overhead"
    assert result.top_container is None
    assert "VM overhead" in result.fallback_message


def test_vm_memory_highlights_top_app_and_fastest_grower() -> None:
    finding = _finding(AlertKind.VM_MEMORY, "vm:memory", 88.0)
    containers = [
        _container("postgres", "db", mem=3 * GIB, mem_growth=0),
        _container("leaky", "app", mem=2 * GIB, mem_growth=int(1.2 * GIB)),
    ]

    result = attribute_finding(
        finding,
        containers,
        vm_cpu=10.0,
        vm_mem_bytes=7 * GIB,
        vm_mem_total=8 * GIB,
    )

    assert result.top_app == "db"
    assert result.top_container == "postgres"
    assert "growing: app" in result.detail
    assert "88%" in result.fallback_message


def test_vm_memory_overhead_dominates() -> None:
    finding = _finding(AlertKind.VM_MEMORY, "vm:memory", 90.0)
    containers = [_container("tiny", "tiny", mem=100 * 1024 * 1024)]

    result = attribute_finding(
        finding,
        containers,
        vm_cpu=5.0,
        vm_mem_bytes=7 * GIB,
        vm_mem_total=8 * GIB,
    )

    assert result.top_app == "VM overhead"
    assert result.top_container is None


def test_vm_load_uses_cpu_and_disk_io() -> None:
    finding = _finding(AlertKind.VM_LOAD, "vm:load", 1.8, cap=1.5)
    # Low CPU, high Disk I/O -> picks disk-heavy app.
    containers = [
        _container("backup", "restic", cpu=3.0, disk_io=80 * 1024 * 1024),
        _container("web", "web", cpu=4.0, disk_io=1024),
    ]

    result = attribute_finding(
        finding, containers, vm_cpu=10.0, vm_mem_bytes=2 * GIB, vm_mem_total=8 * GIB
    )

    assert result.top_app == "restic"
    assert result.top_container == "backup"
    assert "Disk I/O" in result.detail

    # High CPU -> picks CPU-heavy app.
    cpu_containers = [_container("transcode", "plex", cpu=70.0, disk_io=1024)]
    cpu_res = attribute_finding(
        finding,
        cpu_containers,
        vm_cpu=75.0,
        vm_mem_bytes=2 * GIB,
        vm_mem_total=8 * GIB,
    )
    assert cpu_res.top_container == "transcode"
    assert "CPU" in cpu_res.detail


def test_vm_disk_and_swap_attribution() -> None:
    disk = attribute_finding(
        _finding(AlertKind.VM_DISK, "vm:disk", 87.0),
        [],
        vm_cpu=5.0,
        vm_mem_bytes=2 * GIB,
        vm_mem_total=8 * GIB,
    )
    assert disk.top_container is None
    assert disk.title == "VM disk space high"
    assert "87%" in disk.fallback_message

    swap = attribute_finding(
        _finding(AlertKind.VM_SWAP, "vm:swap", 68.0, cap=60.0),
        [_container("java", "app", mem=4 * GIB)],
        vm_cpu=5.0,
        vm_mem_bytes=7 * GIB,
        vm_mem_total=8 * GIB,
    )
    assert swap.top_container == "java"
    assert "68%" in swap.fallback_message


def test_container_cpu_and_memory_attribution() -> None:
    c_cpu = attribute_finding(
        _finding(
            AlertKind.CONTAINER_CPU,
            "container:cpu:worker",
            1.25,
            cap=1.0,
            baseline=0.05,
            trigger=AlertTrigger.ANOMALY,
            severity=Severity.NORMAL,
            container_name="worker",
        ),
        [_container("worker", "jobs", cpu=12.5)],
        vm_cpu=15.0,
        vm_mem_bytes=2 * GIB,
        vm_mem_total=8 * GIB,
    )
    assert c_cpu.top_app == "jobs"
    assert c_cpu.top_container == "worker"
    assert "1.25 cores" in c_cpu.fallback_message

    c_mem = attribute_finding(
        _finding(
            AlertKind.CONTAINER_MEMORY,
            "container:memory:wt",
            89.0,
            cap=85.0,
            container_name="wt",
        ),
        [_container("wt", "wt", mem=320 * 1024 * 1024)],
        vm_cpu=5.0,
        vm_mem_bytes=2 * GIB,
        vm_mem_total=8 * GIB,
    )
    assert c_mem.top_container == "wt"
    assert "89%" in c_mem.fallback_message


def test_deduplicate_suppresses_container_alert_covered_by_vm_alert() -> None:
    vm_cpu = _finding(AlertKind.VM_CPU, "vm:cpu", 90.0)
    c_cpu_same = _finding(
        AlertKind.CONTAINER_CPU,
        "container:cpu:immich_ml",
        2.0,
        container_name="immich_ml",
    )
    c_cpu_other = _finding(
        AlertKind.CONTAINER_CPU,
        "container:cpu:worker",
        1.1,
        container_name="worker",
    )
    attrs = {
        "vm:cpu": attribute_finding(
            vm_cpu,
            [_container("immich_ml", "immich", cpu=85.0)],
            vm_cpu=90.0,
            vm_mem_bytes=2 * GIB,
            vm_mem_total=8 * GIB,
        ),
    }

    kept = deduplicate_findings(
        [vm_cpu, c_cpu_same, c_cpu_other], attrs, active_vm_culprits={}
    )
    assert [f.alert_key for f in kept] == ["vm:cpu", "container:cpu:worker"]

    # Also suppressed when vm:memory is already active for that container.
    c_mem = _finding(
        AlertKind.CONTAINER_MEMORY, "container:memory:db", 90.0, container_name="db"
    )
    kept2 = deduplicate_findings([c_mem], {}, active_vm_culprits={"vm:memory": "db"})
    assert kept2 == []


def test_empty_container_fallbacks_for_cpu_memory_and_load() -> None:
    cpu = attribute_finding(
        _finding(AlertKind.VM_CPU, "vm:cpu", 10.0),
        [_container("idle", "idle", cpu=0.0)],
        vm_cpu=10.0,
        vm_mem_bytes=0,
        vm_mem_total=8 * GIB,
    )
    assert cpu.top_app is None
    assert "VM CPU is 10%" in cpu.fallback_message

    mem = attribute_finding(
        _finding(AlertKind.VM_MEMORY, "vm:memory", 86.0),
        [],
        vm_cpu=5.0,
        vm_mem_bytes=0,
        vm_mem_total=0,
    )
    assert mem.top_app is None
    assert "VM memory is 86%" in mem.fallback_message

    load = attribute_finding(
        _finding(AlertKind.VM_LOAD, "vm:load", 1.7, cap=1.5),
        [],
        vm_cpu=5.0,
        vm_mem_bytes=0,
        vm_mem_total=8 * GIB,
    )
    assert load.top_app is None
    assert "VM load is 1.70x" in load.fallback_message

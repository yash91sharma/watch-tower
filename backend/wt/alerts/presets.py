"""Alert sensitivity presets: hard caps, statistical baselines and sustained windows."""

from dataclasses import dataclass
from typing import Literal, get_args

from pydantic import BaseModel

AlertPreset = Literal["off", "low", "medium", "high"]
ALERT_PRESET_KEYS: tuple[AlertPreset, ...] = get_args(AlertPreset)


@dataclass(frozen=True)
class PresetRules:
    """Numeric rules for one active preset."""

    # Sustained minutes before opening a VM CPU/Memory/Load/Swap alert.
    trigger_minutes: int
    # Sustained minutes below recovery bound before resolving silently.
    recovery_minutes: int
    # VM CPU (% of all cores).
    vm_cpu_cap: float
    vm_cpu_recover: float
    vm_cpu_floor: float
    # VM Memory (% of total RAM).
    vm_mem_cap: float
    vm_mem_recover: float
    vm_mem_rise_delta: float
    vm_mem_rise_floor: float
    # VM Load (load_5 / cores).
    vm_load_cap: float
    vm_load_recover: float
    vm_load_floor: float
    # VM Disk (% used).
    vm_disk_cap: float
    vm_disk_recover: float
    # VM Swap (% used, only when swap_total > 0).
    vm_swap_cap: float
    vm_swap_recover: float
    # Single-container runaway CPU (cores used, sustained minutes).
    container_cpu_cores: float
    container_cpu_minutes: int
    # Container memory near explicit mem_limit (% of mem_limit, sustained minutes).
    container_mem_cap: float
    container_mem_recover: float
    container_mem_minutes: int
    # Robust Z-score threshold (multiples of 1.4826 * MAD).
    z_threshold: float


class AlertPresetOut(BaseModel):
    """Metadata for one preset, sent by /api/settings so the UI stays thin."""

    key: AlertPreset
    label: str
    description: str


PRESET_RULES: dict[Literal["low", "medium", "high"], PresetRules] = {
    "low": PresetRules(
        trigger_minutes=10,
        recovery_minutes=3,
        vm_cpu_cap=92.0,
        vm_cpu_recover=78.0,
        vm_cpu_floor=45.0,
        vm_mem_cap=92.0,
        vm_mem_recover=82.0,
        vm_mem_rise_delta=25.0,
        vm_mem_rise_floor=70.0,
        vm_load_cap=2.0,
        vm_load_recover=1.3,
        vm_load_floor=1.25,
        vm_disk_cap=90.0,
        vm_disk_recover=85.0,
        vm_swap_cap=80.0,
        vm_swap_recover=60.0,
        container_cpu_cores=1.5,
        container_cpu_minutes=15,
        container_mem_cap=92.0,
        container_mem_recover=82.0,
        container_mem_minutes=5,
        z_threshold=6.0,
    ),
    "medium": PresetRules(
        trigger_minutes=5,
        recovery_minutes=3,
        vm_cpu_cap=85.0,
        vm_cpu_recover=70.0,
        vm_cpu_floor=30.0,
        vm_mem_cap=85.0,
        vm_mem_recover=75.0,
        vm_mem_rise_delta=20.0,
        vm_mem_rise_floor=60.0,
        vm_load_cap=1.5,
        vm_load_recover=1.0,
        vm_load_floor=1.0,
        vm_disk_cap=85.0,
        vm_disk_recover=80.0,
        vm_swap_cap=60.0,
        vm_swap_recover=40.0,
        container_cpu_cores=1.0,
        container_cpu_minutes=10,
        container_mem_cap=85.0,
        container_mem_recover=75.0,
        container_mem_minutes=3,
        z_threshold=4.5,
    ),
    "high": PresetRules(
        trigger_minutes=3,
        recovery_minutes=3,
        vm_cpu_cap=75.0,
        vm_cpu_recover=60.0,
        vm_cpu_floor=20.0,
        vm_mem_cap=80.0,
        vm_mem_recover=70.0,
        vm_mem_rise_delta=15.0,
        vm_mem_rise_floor=50.0,
        vm_load_cap=1.25,
        vm_load_recover=0.9,
        vm_load_floor=0.75,
        vm_disk_cap=80.0,
        vm_disk_recover=75.0,
        vm_swap_cap=40.0,
        vm_swap_recover=25.0,
        container_cpu_cores=0.9,
        container_cpu_minutes=5,
        container_mem_cap=80.0,
        container_mem_recover=70.0,
        container_mem_minutes=3,
        z_threshold=3.5,
    ),
}

ALERT_PRESETS: tuple[AlertPresetOut, ...] = (
    AlertPresetOut(
        key="off",
        label="Off",
        description="No resource anomaly alerts.",
    ),
    AlertPresetOut(
        key="low",
        label="Low",
        description=(
            "Alerts only on severe load: CPU or memory >= 92%, disk >= 90%, "
            "load >= 2.0x cores, or large spikes for 10 min."
        ),
    ),
    AlertPresetOut(
        key="medium",
        label="Medium",
        description=(
            "Balanced home-lab alerts: CPU, memory or disk >= 85%, "
            "load >= 1.5x cores, or unusual spikes for 5 min."
        ),
    ),
    AlertPresetOut(
        key="high",
        label="High",
        description=(
            "Sensitive alerts: CPU >= 75%, memory or disk >= 80%, "
            "load >= 1.25x cores, or spikes for 3 min."
        ),
    ),
)


def preset_rules(preset: AlertPreset) -> PresetRules | None:
    """Return the rules for `preset`, or None when alerts are off."""
    return None if preset == "off" else PRESET_RULES[preset]

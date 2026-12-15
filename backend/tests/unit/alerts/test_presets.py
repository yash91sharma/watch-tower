"""Tests for wt.alerts.presets."""

from typing import get_args

from wt.alerts.presets import ALERT_PRESETS, AlertPreset, preset_rules


def test_presets_cover_all_keys() -> None:
    assert tuple(item.key for item in ALERT_PRESETS) == get_args(AlertPreset)
    assert all(item.label and item.description for item in ALERT_PRESETS)


def test_off_has_no_rules_and_active_presets_are_ordered() -> None:
    assert preset_rules("off") is None
    high = preset_rules("high")
    medium = preset_rules("medium")
    low = preset_rules("low")
    assert high is not None
    assert medium is not None
    assert low is not None
    assert high.vm_cpu_cap < medium.vm_cpu_cap < low.vm_cpu_cap
    assert high.trigger_minutes < medium.trigger_minutes < low.trigger_minutes
    assert high.z_threshold < medium.z_threshold < low.z_threshold
    for rules in (high, medium, low):
        assert rules.vm_cpu_recover < rules.vm_cpu_cap
        assert rules.vm_mem_recover < rules.vm_mem_cap
        assert rules.vm_load_recover < rules.vm_load_cap
        assert rules.vm_disk_recover < rules.vm_disk_cap
        assert rules.vm_swap_recover < rules.vm_swap_cap
        assert rules.container_mem_recover < rules.container_mem_cap

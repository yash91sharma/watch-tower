"""Shared VM test constants and helpers for metrics unit tests."""

from pathlib import Path

BLOCK_DEVICES = ["vda", "vdb", "loop0", "ram0", "nbd0", "dm-0", "zram0"]


def write_cpu(root: Path, busy: int, idle: int) -> None:
    """Set the CPU ticks of all cores in /proc/stat (2 cores)."""
    (root / "proc" / "stat").write_text(
        f"cpu  {busy} 0 0 {idle} 0 0 0 0 0 0\ncpu0 0 0 0 0 0 0 0 0 0 0\n"
        "cpu1 0 0 0 0 0 0 0 0 0 0\n"
    )

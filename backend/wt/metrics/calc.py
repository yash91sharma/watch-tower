"""Pure calculations: from two samples of counters to percents and rates.

A counter only goes up until its container restarts. A counter that goes down, or a
first sample with no earlier sample, gives no value (None), not a wrong value.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from statistics import fmean

from wt.docker.types import ContainerStats


@dataclass(frozen=True)
class ContainerValues:
    """The values of a container at one poll. None: no value yet (first poll, restart)."""

    # % of all VM cores (0-100).
    cpu_percent: float | None
    # The number of cores that the container sees (online_cpus).
    cpus: int
    mem_used: int
    mem_limit: int
    # Bytes per second.
    net_rx_bps: float | None
    net_tx_bps: float | None
    disk_read_bps: float | None
    disk_write_bps: float | None


def share_percent(part_delta: int, total_delta: int) -> float | None:
    """The part of the total, in % (0-100). None if a delta is not valid."""
    if part_delta < 0 or total_delta <= 0:
        return None
    # The counters are not read at the same instant, so the part can be a bit larger.
    return min(part_delta / total_delta * 100, 100.0)


def percent(part: int, whole: int) -> float | None:
    """The part of the whole, in %. None if the whole is 0 (for example no swap)."""
    return part / whole * 100 if whole > 0 else None


def cores_used(percent: float | None, cpus: int) -> float | None:
    """The number of cores that a % of all cores is."""
    return None if percent is None else percent / 100 * cpus


def disk_io_bps(read: float | None, write: float | None) -> float | None:
    """Disk I/O: read plus write bytes/s. None if both are unknown."""
    if read is None and write is None:
        return None
    return (read or 0.0) + (write or 0.0)


def memory_used(stats: ContainerStats) -> int:
    """Used memory: usage minus the inactive file cache (the same as `docker stats`)."""
    return max(stats.mem_usage - stats.mem_inactive_file, 0)


def rate(before: int, after: int, seconds: float) -> float | None:
    """The change per second. None if the counter went down or no time passed."""
    if seconds <= 0 or after < before:
        return None
    return (after - before) / seconds


def container_values(
    before: ContainerStats | None, after: ContainerStats
) -> ContainerValues:
    """The values from the last sample (`before`, None at the first poll) and this one."""
    cpu = net_rx = net_tx = disk_read = disk_write = None
    if before is not None:
        seconds = (after.time - before.time).total_seconds()
        cpu = share_percent(
            after.cpu_total - before.cpu_total, after.system_cpu - before.system_cpu
        )
        net_rx = rate(before.net_rx, after.net_rx, seconds)
        net_tx = rate(before.net_tx, after.net_tx, seconds)
        disk_read = rate(before.disk_read, after.disk_read, seconds)
        disk_write = rate(before.disk_write, after.disk_write, seconds)
    return ContainerValues(
        cpu_percent=cpu,
        cpus=after.online_cpus,
        mem_used=memory_used(after),
        mem_limit=after.mem_limit,
        net_rx_bps=net_rx,
        net_tx_bps=net_tx,
        disk_read_bps=disk_read,
        disk_write_bps=disk_write,
    )


def mean(values: Iterable[float | None]) -> float | None:
    """The average of the values that are not None. None if there are none."""
    known = [value for value in values if value is not None]
    return fmean(known) if known else None


def mean_int(values: Iterable[int]) -> int:
    """The rounded average (for byte counts)."""
    return round(fmean(values))


def total[N: (int, float)](values: Iterable[N | None]) -> N | None:
    """The sum of the values that are not None. None if there are none."""
    it = (value for value in values if value is not None)
    first = next(it, None)
    # Start from the first value, so that a sum of ints stays an int for the type check.
    return None if first is None else sum(it, start=first)

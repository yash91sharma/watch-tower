"""The metric rows: the averages of a step, and the rollup of the tiers.

`vm_average` and `container_average` make the row of one step from the polls of a minute
(the sampler) or from the rows of a shorter tier (the rollup). The average skips null
values. Totals and limits take the last value.
"""

from collections.abc import Sequence
from datetime import datetime
from statistics import fmean

from sqlmodel import Session

from wt.db import LOCAL_HOST_ID
from wt.db.models import ContainerSample, MetricTier, VmSample
from wt.db.samples import Rollup, due_rollups, select_samples, upsert_samples
from wt.metrics.calc import ContainerValues, mean, mean_int
from wt.metrics.vm import VmValues

# The network in and out (bytes/s) of the VM at one poll or in one step.
Network = tuple[float | None, float | None]


def vm_average[T: (VmValues, VmSample)](
    rows: Sequence[T], net: Sequence[Network], tier: MetricTier, time: datetime
) -> VmSample:
    """The VM row of one step. `net` has the network of each row (the VM poll values
    have no network: the sampler adds up the containers).
    """
    return VmSample(
        host_id=LOCAL_HOST_ID,
        tier=tier,
        time=time,
        cpu_percent=mean(r.cpu_percent for r in rows),
        mem_used=mean_int(r.mem_used for r in rows),
        mem_total=rows[-1].mem_total,
        swap_used=mean_int(r.swap_used for r in rows),
        swap_total=rows[-1].swap_total,
        load_1=fmean(r.load_1 for r in rows),
        load_5=fmean(r.load_5 for r in rows),
        load_15=fmean(r.load_15 for r in rows),
        disk_used=rows[-1].disk_used,
        disk_total=rows[-1].disk_total,
        disk_read_bps=mean(r.disk_read_bps for r in rows),
        disk_write_bps=mean(r.disk_write_bps for r in rows),
        net_rx_bps=mean(rx for rx, _ in net),
        net_tx_bps=mean(tx for _, tx in net),
    )


def container_average[T: (ContainerValues, ContainerSample)](
    container_id: int, rows: Sequence[T], tier: MetricTier, time: datetime
) -> ContainerSample:
    """The container row of one step."""
    return ContainerSample(
        container_id=container_id,
        tier=tier,
        time=time,
        cpu_percent=mean(r.cpu_percent for r in rows),
        mem_used=mean_int(r.mem_used for r in rows),
        mem_limit=rows[-1].mem_limit,
        net_rx_bps=mean(r.net_rx_bps for r in rows),
        net_tx_bps=mean(r.net_tx_bps for r in rows),
        disk_read_bps=mean(r.disk_read_bps for r in rows),
        disk_write_bps=mean(r.disk_write_bps for r in rows),
    )


def roll_up_metrics(session: Session, now: datetime) -> None:
    """Save the rollup rows that are due at `now`. The caller commits."""
    for rollup in due_rollups(now):
        _roll_up_containers(session, rollup)
        _roll_up_vm(session, rollup)


def _roll_up_containers(session: Session, rollup: Rollup) -> None:
    steps: dict[tuple[int, datetime], list[ContainerSample]] = {}
    for row in session.exec(
        select_samples(ContainerSample, rollup.source, rollup.start, rollup.end)
    ):
        key = (row.container_id, rollup.step_start(row.time))
        steps.setdefault(key, []).append(row)
    upsert_samples(
        session,
        ContainerSample,
        [
            container_average(container_id, rows, rollup.target, start)
            for (container_id, start), rows in steps.items()
        ],
    )


def _roll_up_vm(session: Session, rollup: Rollup) -> None:
    steps: dict[datetime, list[VmSample]] = {}
    for row in session.exec(
        select_samples(VmSample, rollup.source, rollup.start, rollup.end)
    ):
        steps.setdefault(rollup.step_start(row.time), []).append(row)
    upsert_samples(
        session,
        VmSample,
        [
            vm_average(
                rows,
                [(row.net_rx_bps, row.net_tx_bps) for row in rows],
                rollup.target,
                start,
            )
            for start, rows in steps.items()
        ],
    )

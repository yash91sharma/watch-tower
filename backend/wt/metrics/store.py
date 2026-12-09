"""The metric rows: the averages of a step, and the rollup of the tiers.

`vm_average` and `container_average` make the row of one step from the polls of a minute
(the sampler) or from the rows of a shorter tier (the rollup). The average skips null
values. Totals and limits take the last value.

The sampler calls `roll_up` after it saves a minute. At each 15-min boundary, WT saves
the average of the minutes of each quarter of the last hour. At each hour, it also saves
the average of the quarters of each hour of the last 6 hours. Thus a short stop of WT
loses no step, and a second rollup of a step gives the same row (merge on the key).
"""

from collections.abc import Sequence
from datetime import datetime, timedelta
from statistics import fmean

from sqlalchemy import Engine
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlmodel import Session, col, select
from sqlmodel.sql.expression import SelectOfScalar

from wt.db import LOCAL_HOST_ID
from wt.db.models import ContainerSample, MetricTier, VmSample
from wt.metrics.calc import ContainerValues, mean, mean_int
from wt.metrics.vm import VmValues

QUARTER = timedelta(minutes=15)
HOUR = timedelta(hours=1)
TIER_STEPS = {
    MetricTier.MINUTE: timedelta(minutes=1),
    MetricTier.QUARTER: QUARTER,
    MetricTier.HOUR: HOUR,
}
# The steps that each rollup does again (see the module doc).
QUARTERS_BACK = 4
HOURS_BACK = 6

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


def select_samples[T: (ContainerSample, VmSample)](
    table: type[T], tier: MetricTier, start: datetime, end: datetime
) -> SelectOfScalar[T]:
    """The rows of a tier in [start, end), oldest first."""
    return (
        select(table)
        .where(col(table.tier) == tier, col(table.time) >= start, col(table.time) < end)
        .order_by(col(table.time))
    )


_VM_PK = ("host_id", "tier", "time")
_CONTAINER_PK = ("container_id", "tier", "time")


def upsert_samples[T: (ContainerSample, VmSample)](
    session: Session, table: type[T], rows: Sequence[T]
) -> None:
    """Batch-upsert metric sample rows without per-row SELECT round-trips."""
    if not rows:
        return
    pk = _CONTAINER_PK if table is ContainerSample else _VM_PK
    stmt = sqlite_insert(table).values([row.model_dump() for row in rows])
    update_cols = {
        name: getattr(stmt.excluded, name)
        for name in table.model_fields
        if name not in pk
    }
    session.exec(stmt.on_conflict_do_update(index_elements=list(pk), set_=update_cols))


def roll_up(engine: Engine, now: datetime) -> None:
    """Save the rollup rows that are due at `now` (the start of the new minute)."""
    if now.minute % 15:
        return
    with Session(engine) as session:
        roll_up_session(session, now)
        session.commit()


def roll_up_session(session: Session, now: datetime) -> None:
    """Save the rollup rows that are due at `now` inside an existing session."""
    if now.minute % 15:
        return
    _roll_window(
        session, MetricTier.MINUTE, MetricTier.QUARTER, QUARTER, QUARTERS_BACK, now
    )
    if now.minute == 0:
        _roll_window(
            session, MetricTier.QUARTER, MetricTier.HOUR, HOUR, HOURS_BACK, now
        )


def _roll_window(
    session: Session,
    source: MetricTier,
    target: MetricTier,
    step: timedelta,
    count: int,
    end: datetime,
) -> None:
    """Save the averages of `source` rows across `[end - count * step, end)`."""
    window_start = end - count * step

    def bucket_start(when: datetime) -> datetime:
        return window_start + ((when - window_start) // step) * step

    per_container: dict[tuple[int, datetime], list[ContainerSample]] = {}
    for row in session.exec(select_samples(ContainerSample, source, window_start, end)):
        per_container.setdefault((row.container_id, bucket_start(row.time)), []).append(
            row
        )
    upsert_samples(
        session,
        ContainerSample,
        [
            container_average(container_id, rows, target, start)
            for (container_id, start), rows in per_container.items()
        ],
    )

    per_vm: dict[datetime, list[VmSample]] = {}
    for row in session.exec(select_samples(VmSample, source, window_start, end)):
        per_vm.setdefault(bucket_start(row.time), []).append(row)
    upsert_samples(
        session,
        VmSample,
        [
            vm_average(
                rows, [(row.net_rx_bps, row.net_tx_bps) for row in rows], target, start
            )
            for start, rows in per_vm.items()
        ],
    )

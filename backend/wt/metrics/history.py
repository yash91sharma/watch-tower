"""Metrics history queries, time-slot alignment, sparklines, and chart assembly."""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel
from sqlmodel import Session, col, select

from wt import clock
from wt.db import LOCAL_HOST_ID
from wt.db.models import (
    ContainerSample,
    Event,
    EventKind,
    LogSample,
    MetricTier,
    ResourceAlert,
    VmSample,
)
from wt.db.samples import TIER_STEPS, select_samples
from wt.docker.inventory import Inventory

RangeKey = Literal["1h", "6h", "24h", "7d", "30d"]
# The UI formats the axis ticks from the unit.
Unit = Literal["percent", "bytes", "bytes_per_second", "load", "per_minute", "ms"]


class RangeOut(BaseModel):
    # For the `range` query of the history routes.
    key: RangeKey
    label: str


@dataclass(frozen=True)
class ChartRange:
    label: str
    length: timedelta
    # The rows that the range reads (see METRIC_MAX_AGE).
    tier: MetricTier


# The chart ranges, in the order of the dropdown.
CHART_RANGES: dict[RangeKey, ChartRange] = {
    "1h": ChartRange("1 hour", timedelta(hours=1), MetricTier.MINUTE),
    "6h": ChartRange("6 hours", timedelta(hours=6), MetricTier.MINUTE),
    "24h": ChartRange("24 hours", timedelta(hours=24), MetricTier.MINUTE),
    "7d": ChartRange("7 days", timedelta(days=7), MetricTier.QUARTER),
    "30d": ChartRange("30 days", timedelta(days=30), MetricTier.HOUR),
}
RANGES = [RangeOut(key=key, label=item.label) for key, item in CHART_RANGES.items()]


class Sparkline(BaseModel):
    """One value per minute slot, oldest first. Null: no value in that minute."""

    cpu: list[float | None]
    mem: list[int | None]


class SparklinesOut(BaseModel):
    # By container name: all shown containers, also the stopped ones.
    containers: dict[str, Sparkline]


class SeriesOut(BaseModel):
    key: str
    label: str
    # One value per time slot. Null: no value in the slot.
    values: list[float | None]


class ChartOut(BaseModel):
    key: str
    title: str
    unit: Unit
    # The largest top of the y axis (100 for a percent, the memory total or limit).
    # Null: no limit. The UI scales the axis to the values, up to this max.
    max: float | None
    series: list[SeriesOut]
    stacked: bool = False
    note: str | None = None


MarkerKind = Literal[
    "update", "crash", "out_of_memory", "down", "restart_loop", "alert"
]
_EVENT_MARKERS: dict[EventKind, MarkerKind] = {
    EventKind.VERSION_CHANGED: "update",
    EventKind.CRASHED: "crash",
    EventKind.CRASH_RESTARTED: "crash",
    EventKind.OUT_OF_MEMORY: "out_of_memory",
    EventKind.DOWN: "down",
    EventKind.RESTART_LOOP: "restart_loop",
}
_MARKER_LABELS: dict[MarkerKind, str] = {
    "crash": "Crashed",
    "out_of_memory": "Out of memory",
    "down": "Down",
    "restart_loop": "Restart loop",
}


class MarkerOut(BaseModel):
    """A dashed line on the charts of a container."""

    # Unix seconds.
    time: int
    kind: MarkerKind
    label: str
    # True: an update that made the app worse (a red marker).
    worse: bool


class HistoryOut(BaseModel):
    range: RangeKey
    # The start of each slot (Unix seconds), oldest first.
    times: list[int]
    charts: list[ChartOut]
    # The text for the charts when the range has no values. Null: it has values.
    empty_label: str | None
    # The container charts: the updates, crashes, out of memory, down, restart
    # loops and alerts.
    markers: list[MarkerOut] = []


# The empty_label of a range with no values, by tier.
_EMPTY_LABELS = {
    MetricTier.MINUTE: "No values in this range.",
    MetricTier.QUARTER: (
        "No values in this range. It shows 15-minute averages: "
        "WT makes one after each full 15 minutes."
    ),
    MetricTier.HOUR: (
        "No values in this range. It shows 1-hour averages: "
        "WT makes one after each full hour."
    ),
}


class TimeSlots:
    """The time slots of a range. The current step is not in it (it is not saved yet)."""

    def __init__(self, range_key: RangeKey) -> None:
        chart_range = CHART_RANGES[range_key]
        self.range_key: RangeKey = range_key
        self.tier = chart_range.tier
        self.step = TIER_STEPS[self.tier]
        now = clock.now()
        # The start of the current step: the minute, the quarter or the hour. Each step
        # divides a day, so the rest of the time since year 1 gives it.
        end = now - (now - datetime.min.replace(tzinfo=now.tzinfo)) % self.step
        self.start = end - chart_range.length
        self.end = end
        self.count = int(chart_range.length / self.step)

    def times(self) -> list[int]:
        start_ts = int(self.start.timestamp())
        step_s = int(self.step.total_seconds())
        return list(range(start_ts, start_ts + self.count * step_s, step_s))

    def index(self, time: datetime) -> int:
        return (time - self.start) // self.step


def container_markers(
    session: Session, container_id: int, name: str, slots: TimeSlots
) -> list[MarkerOut]:
    """The updates, crashes, down, restart loops and alerts of a container in the range,
    oldest first.
    """
    markers: list[tuple[datetime, MarkerOut]] = []
    events = session.exec(
        select(Event).where(
            Event.container_id == container_id,
            col(Event.kind).in_(_EVENT_MARKERS),
            col(Event.time) >= slots.start,
            col(Event.time) < slots.end,
        )
    )
    for event in events:
        kind = _EVENT_MARKERS[event.kind]
        if kind == "update":
            label = " ".join(part for part in ("Updated", event.detail) if part)
            if event.impact_label:
                label += f". {event.impact_label}"
        else:
            label = _MARKER_LABELS[kind]
        marker = MarkerOut(
            time=int(event.time.timestamp()),
            kind=kind,
            label=label,
            worse=bool(event.impact_worse),
        )
        markers.append((event.time, marker))
    alerts = session.exec(
        select(ResourceAlert).where(
            ResourceAlert.container_name == name,
            col(ResourceAlert.started_at) >= slots.start,
            col(ResourceAlert.started_at) < slots.end,
        )
    )
    for alert in alerts:
        marker = MarkerOut(
            time=int(alert.started_at.timestamp()),
            kind="alert",
            label=alert.title,
            worse=False,
        )
        markers.append((alert.started_at, marker))
    markers.sort(key=lambda item: item[0])
    return [marker for _, marker in markers]


def sparklines(session: Session, inventory: Inventory) -> SparklinesOut:
    """CPU and memory of the last 60 full minutes (the `1m` rows) for each container."""
    slots = TimeSlots("1h")
    names = {row.id: row.name for row, _ in inventory.live_rows(session)}
    lines = {
        name: Sparkline(cpu=[None] * slots.count, mem=[None] * slots.count)
        for name in names.values()
    }
    rows = session.exec(
        select(
            ContainerSample.container_id,
            ContainerSample.time,
            ContainerSample.cpu_percent,
            ContainerSample.mem_used,
        )
        .where(
            col(ContainerSample.tier) == slots.tier,
            col(ContainerSample.time) >= slots.start,
            col(ContainerSample.time) < slots.end,
            col(ContainerSample.container_id).in_(names),
        )
        .order_by(col(ContainerSample.time))
    ).all()
    for cid, sample_time, cpu_percent, mem_used in rows:
        slot = slots.index(sample_time)
        line = lines[names[cid]]
        line.cpu[slot] = cpu_percent
        line.mem[slot] = mem_used
    return SparklinesOut(containers=lines)


def vm_history(session: Session, range_key: RangeKey) -> HistoryOut:
    """The VM charts of a range: CPU, memory, disk I/O, network and load."""
    slots = TimeSlots(range_key)
    rows = vm_rows(session, slots)
    charts = [
        _cpu_chart(slots, rows),
        _memory_chart(slots, rows, rows[-1].mem_total if rows else None),
        _disk_io_chart(slots, rows),
        network_chart(slots, rows),
        load_chart(slots, rows),
    ]
    return build_history(slots, bool(rows), charts)


def vm_rows(session: Session, slots: TimeSlots) -> Sequence[VmSample]:
    """The VM rows of a range, oldest first."""
    return session.exec(
        select_samples(VmSample, slots.tier, slots.start, slots.end).where(
            VmSample.host_id == LOCAL_HOST_ID
        )
    ).all()


def container_history(
    session: Session, container_id: int, name: str, range_key: RangeKey
) -> HistoryOut:
    """The container charts of a range: CPU, memory, network and disk I/O."""
    slots = TimeSlots(range_key)
    rows = session.exec(
        select_samples(ContainerSample, slots.tier, slots.start, slots.end).where(
            ContainerSample.container_id == container_id
        )
    ).all()
    charts = [
        _cpu_chart(slots, rows),
        _memory_chart(slots, rows, rows[-1].mem_limit if rows else None),
        network_chart(slots, rows),
        _disk_io_chart(slots, rows),
    ]
    markers = container_markers(session, container_id, name, slots)
    return build_history(slots, bool(rows), charts, markers)


def build_series[T: (VmSample, ContainerSample, LogSample)](
    slots: TimeSlots,
    rows: Iterable[T],
    key: str,
    label: str,
    value: Callable[[T], float | None],
) -> SeriesOut:
    """The value of each row in its time slot."""
    values: list[float | None] = [None] * slots.count
    for row in rows:
        values[slots.index(row.time)] = value(row)
    return SeriesOut(key=key, label=label, values=values)


def _cpu_chart[T: (VmSample, ContainerSample)](
    slots: TimeSlots, rows: Sequence[T]
) -> ChartOut:
    return ChartOut(
        key="cpu",
        title="CPU",
        unit="percent",
        max=100,
        series=[build_series(slots, rows, "cpu", "CPU", lambda r: r.cpu_percent)],
    )


def _memory_chart[T: (VmSample, ContainerSample)](
    slots: TimeSlots, rows: Sequence[T], memory_max: float | None
) -> ChartOut:
    """`memory_max`: the memory total or limit."""
    return ChartOut(
        key="memory",
        title="Memory",
        unit="bytes",
        max=memory_max,
        series=[build_series(slots, rows, "used", "Used", lambda r: r.mem_used)],
    )


def network_chart[T: (VmSample, ContainerSample)](
    slots: TimeSlots, rows: Sequence[T]
) -> ChartOut:
    """Network in and out."""
    return ChartOut(
        key="network",
        title="Network",
        unit="bytes_per_second",
        max=None,
        series=[
            build_series(slots, rows, "rx", "In", lambda r: r.net_rx_bps),
            build_series(slots, rows, "tx", "Out", lambda r: r.net_tx_bps),
        ],
    )


def _disk_io_chart[T: (VmSample, ContainerSample)](
    slots: TimeSlots, rows: Sequence[T]
) -> ChartOut:
    return ChartOut(
        key="disk_io",
        title="Disk I/O",
        unit="bytes_per_second",
        max=None,
        series=[
            build_series(slots, rows, "read", "Read", lambda r: r.disk_read_bps),
            build_series(slots, rows, "write", "Write", lambda r: r.disk_write_bps),
        ],
    )


def load_chart(
    slots: TimeSlots, rows: Sequence[VmSample], note: str | None = None
) -> ChartOut:
    """The VM load average of 1, 5 and 15 minutes."""
    return ChartOut(
        key="load",
        title="Load",
        unit="load",
        max=None,
        series=[
            build_series(slots, rows, "load_1", "1 min", lambda r: r.load_1),
            build_series(slots, rows, "load_5", "5 min", lambda r: r.load_5),
            build_series(slots, rows, "load_15", "15 min", lambda r: r.load_15),
        ],
        note=note,
    )


def build_history(
    slots: TimeSlots,
    has_rows: bool,
    charts: list[ChartOut],
    markers: list[MarkerOut] | None = None,
) -> HistoryOut:
    return HistoryOut(
        range=slots.range_key,
        times=slots.times(),
        charts=charts,
        empty_label=None if has_rows else _EMPTY_LABELS[slots.tier],
        markers=markers or [],
    )

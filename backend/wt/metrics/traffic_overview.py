"""The traffic parts of the Overview (the Traffic (24 h) tiles, the least used apps, the
Requests and Errors tabs of the last hour) and the Traffic column of the Apps table.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from pydantic import BaseModel
from sqlalchemy import func
from sqlmodel import Session, col, select

from wt.alerts.traffic import TRAFFIC_KINDS
from wt.db.models import Container, LogSample, MetricTier, ResourceAlert
from wt.docker.inventory import LiveGroup
from wt.logs.counts import format_ms, percentile
from wt.metrics.breakdown import AppMetric, BreakdownSlice, app_entries, build_slices
from wt.metrics.history import TimeSlots

DAY = timedelta(hours=24)
MONTH = timedelta(days=30)
HOUR = timedelta(hours=1)
# An app needs this many requests for the server error and the slowest app tiles.
MIN_REQUESTS = 20
LEAST_USED_APPS = 2


class TileOut(BaseModel):
    key: str
    label: str
    value_label: str
    # The worst app, for example "photos: 8,000". None: no app.
    app_label: str | None
    # The page of the worst app.
    path: str | None


class TrafficOverviewOut(BaseModel):
    title: str
    tiles: list[TileOut]
    # For example "Least used in 30 days: docs (3 requests), wiki (40)". None: less than 2
    # apps with requests.
    least_used_label: str | None


class TrafficOut(BaseModel):
    """The Traffic column of a container in the Apps table."""

    # For example "12/min · 0.4%" for the last hour. "-": no requests.
    label: str
    # For narrow screens: "12/min".
    short_label: str
    # An open traffic or log alert (a red dot).
    alert: bool
    # The requests of each of the last 60 full minutes, oldest first.
    requests: list[float | None]


@dataclass
class TrafficSums:
    """The sums of the counts of one container (or app) in a range."""

    requests: int = 0
    status_5xx: int = 0
    errors: int = 0
    failed_logins: int = 0
    durations: list[int] = field(default_factory=lambda: [0] * 7)


def _number(value: float) -> str:
    return f"{round(value):,}"


def _rate(per_minute: float) -> str:
    return f"{per_minute:.0f}/min" if per_minute >= 10 else f"{per_minute:.1f}/min"


def traffic_sums(
    session: Session,
    ids: Sequence[int],
    tier: MetricTier,
    start: datetime,
    durations: bool = False,
) -> dict[int, TrafficSums]:
    """The sums of each container from `start`. With `durations`, also the ranges and
    the failed logins (this reads the rows one at a time).
    """
    result: dict[int, TrafficSums] = {}
    if durations:
        for row in session.exec(
            select(LogSample).where(
                LogSample.tier == tier,
                col(LogSample.time) >= start,
                col(LogSample.container_id).in_(ids),
            )
        ):
            item = result.setdefault(row.container_id, TrafficSums())
            item.requests += row.requests
            item.status_5xx += row.status_5xx
            item.errors += row.errors
            item.failed_logins += row.failed_logins
            item.durations = [
                a + b for a, b in zip(item.durations, row.durations, strict=True)
            ]
        return result
    for container_id, requests, status_5xx, errors in session.exec(
        select(
            LogSample.container_id,
            func.sum(LogSample.requests),
            func.sum(LogSample.status_5xx),
            func.sum(LogSample.errors),
        )
        .where(
            LogSample.tier == tier,
            col(LogSample.time) >= start,
            col(LogSample.container_id).in_(ids),
        )
        .group_by(col(LogSample.container_id))
    ):
        result[container_id] = TrafficSums(requests, status_5xx, errors)
    return result


@dataclass(frozen=True)
class _App:
    key: str
    label: str
    path: str
    sums: TrafficSums


def _apps(
    groups: Sequence[LiveGroup], ids: dict[str, int], sums: dict[int, TrafficSums]
) -> list[_App]:
    """The sums of each app (a Compose project is 1 app)."""
    apps: list[_App] = []
    for key, label, path, names in app_entries(groups):
        total = TrafficSums()
        for name in names:
            item = sums.get(ids[name])
            if item is None:
                continue
            total.requests += item.requests
            total.status_5xx += item.status_5xx
            total.errors += item.errors
            total.durations = [
                a + b for a, b in zip(total.durations, item.durations, strict=True)
            ]
        apps.append(_App(key, label, path, total))
    return apps


def _ids(groups: Iterable[LiveGroup]) -> dict[str, int]:
    return {
        row.name: row.id
        for group in groups
        for row, _ in group.members
        if row.id is not None
    }


def traffic_overview(
    session: Session, groups: Sequence[LiveGroup], now: datetime
) -> TrafficOverviewOut | None:
    """The Traffic (24 h) tiles. None with no requests and no error lines in 24 hours.
    The tiles use the 15-minute rows (the last 15 minutes are not in them yet).
    """
    ids = _ids(groups)
    apps = _apps(
        groups,
        ids,
        traffic_sums(session, list(ids.values()), MetricTier.QUARTER, now - DAY, True),
    )
    requests = sum(app.sums.requests for app in apps)
    errors = sum(app.sums.errors for app in apps)
    if not requests and not errors:
        return None
    busy = [app for app in apps if app.sums.requests >= MIN_REQUESTS]
    most = max(apps, key=lambda app: (app.sums.requests, app.label))
    tiles = [
        TileOut(
            key="requests",
            label="Requests",
            value_label=_number(requests),
            app_label=f"{most.label}: {_number(most.sums.requests)}"
            if requests
            else None,
            path=most.path if requests else None,
        ),
        _server_errors_tile(apps, busy),
        _slowest_tile(busy),
        _error_lines_tile(apps, errors),
    ]
    return TrafficOverviewOut(
        title="Traffic (24 h)",
        tiles=tiles,
        least_used_label=_least_used(session, groups, ids, now),
    )


def _percent(sums: TrafficSums) -> float:
    return sums.status_5xx / sums.requests * 100


def _server_errors_tile(apps: Sequence[_App], busy: Sequence[_App]) -> TileOut:
    requests = sum(app.sums.requests for app in apps)
    errors = sum(app.sums.status_5xx for app in apps)
    worst = max(busy, key=lambda app: (_percent(app.sums), app.label), default=None)
    return TileOut(
        key="server_errors",
        label="Server errors",
        value_label=f"{errors / requests * 100:.1f}%" if requests else "-",
        app_label=f"{worst.label}: {_percent(worst.sums):.1f}%" if worst else None,
        path=worst.path if worst else None,
    )


def _slowest_tile(busy: Sequence[_App]) -> TileOut:
    timed = [
        (p95, app)
        for app in busy
        if (p95 := percentile(app.sums.durations, 0.95)) is not None
    ]
    if not timed:
        return TileOut(
            key="slowest",
            label="Slowest app (p95)",
            value_label="-",
            app_label=None,
            path=None,
        )
    p95, app = max(timed, key=lambda item: (item[0], item[1].label))
    return TileOut(
        key="slowest",
        label="Slowest app (p95)",
        value_label=format_ms(p95),
        app_label=app.label,
        path=app.path,
    )


def _error_lines_tile(apps: Sequence[_App], errors: int) -> TileOut:
    worst = max(apps, key=lambda app: (app.sums.errors, app.label))
    return TileOut(
        key="error_lines",
        label="Error lines",
        value_label=_number(errors),
        app_label=f"{worst.label}: {_number(worst.sums.errors)}" if errors else None,
        path=worst.path if errors else None,
    )


def _least_used(
    session: Session, groups: Sequence[LiveGroup], ids: dict[str, int], now: datetime
) -> str | None:
    """The apps with the fewest requests in 30 days (from the 1-hour rows). WT knows only
    the apps that got 1 request or more.
    """
    apps = [
        app
        for app in _apps(
            groups,
            ids,
            traffic_sums(session, list(ids.values()), MetricTier.HOUR, now - MONTH),
        )
        if app.sums.requests
    ]
    if len(apps) < LEAST_USED_APPS:
        return None
    apps.sort(key=lambda app: (app.sums.requests, app.label))
    first, *rest = apps[:LEAST_USED_APPS]
    unit = "request" if first.sums.requests == 1 else "requests"
    parts = [f"{first.label} ({_number(first.sums.requests)} {unit})"]
    parts += [f"{app.label} ({_number(app.sums.requests)})" for app in rest]
    return "Least used in 30 days: " + ", ".join(parts)


def traffic_breakdown(
    session: Session, groups: Sequence[LiveGroup], now: datetime
) -> tuple[list[BreakdownSlice], list[BreakdownSlice]]:
    """The Requests and the Errors tabs of Top apps now: the last hour, by app."""
    ids = _ids(groups)
    apps = _apps(
        groups,
        ids,
        traffic_sums(session, list(ids.values()), MetricTier.MINUTE, now - HOUR),
    )

    requests = sorted(
        (
            AppMetric(app.key, app.label, app.sums.requests, app.path)
            for app in apps
            if app.sums.requests
        ),
        key=lambda item: (-item.value, item.label),
    )
    errors = sorted(
        (
            AppMetric(
                app.key, app.label, app.sums.status_5xx + app.sums.errors, app.path
            )
            for app in apps
            if app.sums.status_5xx + app.sums.errors
        ),
        key=lambda item: (-item.value, item.label),
    )
    return build_slices(requests, None, _number), build_slices(errors, None, _number)


def container_traffic(
    session: Session, rows: Sequence[Container]
) -> dict[str, TrafficOut]:
    """The Traffic column of the containers with requests in the last hour or an open
    traffic or log alert.
    """
    slots = TimeSlots("1h")
    names = {row.id: row.name for row in rows if row.id is not None}
    lines: dict[str, list[float | None]] = {}
    sums: dict[str, TrafficSums] = {}
    for item in session.exec(
        select(LogSample).where(
            LogSample.tier == MetricTier.MINUTE,
            col(LogSample.time) >= slots.start,
            col(LogSample.time) < slots.end,
            col(LogSample.container_id).in_(list(names)),
            col(LogSample.requests) > 0,
        )
    ):
        name = names[item.container_id]
        lines.setdefault(name, [None] * slots.count)[slots.index(item.time)] = (
            item.requests
        )
        total = sums.setdefault(name, TrafficSums())
        total.requests += item.requests
        total.status_5xx += item.status_5xx
    alerts = set(
        session.exec(
            select(ResourceAlert.container_name).where(
                col(ResourceAlert.resolved_at).is_(None),
                col(ResourceAlert.kind).in_(TRAFFIC_KINDS),
            )
        )
    )
    result: dict[str, TrafficOut] = {}
    for name in names.values():
        total = sums.get(name)
        if total is None and name not in alerts:
            continue
        if total is None:
            label = short = "-"
        else:
            short = _rate(total.requests / slots.count)
            label = f"{short} · {_percent(total):.1f}%"
        result[name] = TrafficOut(
            label=label,
            short_label=short,
            alert=name in alerts,
            requests=lines.get(name, [None] * slots.count),
        )
    return result

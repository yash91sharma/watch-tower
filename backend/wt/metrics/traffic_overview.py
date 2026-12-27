"""The traffic parts of the Overview (the Traffic (24 h) tiles, the least used apps, the
Requests and Errors tabs of the last hour) and the Traffic column of the Apps table.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from wt.db.models import Container, LogSample, MetricTier, empty_durations
from wt.db.samples import HOUR
from wt.docker.inventory import LiveGroup
from wt.logs.counts import Counts, format_ms
from wt.metrics.breakdown import (
    App,
    AppMetric,
    BreakdownSlice,
    build_slices,
    list_apps,
    rank_apps,
)
from wt.metrics.history import TimeSlots

DAY = timedelta(hours=24)
MONTH = timedelta(days=30)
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


def _number(value: float) -> str:
    return f"{round(value):,}"


def _rate(per_minute: float) -> str:
    return f"{per_minute:.0f}/min" if per_minute >= 10 else f"{per_minute:.1f}/min"


def traffic_sums(
    session: Session,
    ids: Collection[int],
    tier: MetricTier,
    start: datetime,
    *,
    with_durations: bool = True,
) -> dict[int, Counts]:
    """The requests, server errors, error lines, failed logins and response times of each
    container from `start`. SQLite makes the sums, so WT does not load the rows.

    The response times are JSON: they take most of the time of the query. Set
    `with_durations` to False if you do not use them (then they are all 0).
    """
    ranges = len(empty_durations()) if with_durations else 0
    rows = session.connection().execute(
        sa_select(
            col(LogSample.container_id),
            func.sum(LogSample.requests),
            func.sum(LogSample.status_5xx),
            func.sum(LogSample.errors),
            func.sum(LogSample.failed_logins),
            *(
                func.sum(func.json_extract(LogSample.durations, f"$[{index}]"))
                for index in range(ranges)
            ),
        )
        .where(
            col(LogSample.tier) == tier,
            col(LogSample.time) >= start,
            col(LogSample.container_id).in_(ids),
        )
        .group_by(col(LogSample.container_id))
    )
    result: dict[int, Counts] = {}
    for row in rows:
        values: list[int] = list(row)
        container_id, requests, status_5xx, errors, failed_logins, *durations = values
        result[container_id] = Counts(
            requests=requests,
            status_5xx=status_5xx,
            errors=errors,
            failed_logins=failed_logins,
            durations=durations or empty_durations(),
        )
    return result


@dataclass(frozen=True)
class _AppCounts:
    app: App
    counts: Counts


def _app_counts(
    session: Session,
    groups: Sequence[LiveGroup],
    tier: MetricTier,
    start: datetime,
    *,
    with_durations: bool = False,
) -> list[_AppCounts]:
    """The sums of each app (a Compose project is 1 app) from `start`."""
    ids = {row.name: row.id for group in groups for row, _ in group.members}
    sums = traffic_sums(
        session,
        [item for item in ids.values() if item is not None],
        tier,
        start,
        with_durations=with_durations,
    )
    return [
        _AppCounts(
            app,
            Counts.total(
                counts
                for name in app.container_names
                if (counts := sums.get(ids[name] or 0)) is not None
            ),
        )
        for app in list_apps(groups)
    ]


def traffic_overview(
    session: Session, groups: Sequence[LiveGroup], now: datetime
) -> TrafficOverviewOut | None:
    """The Traffic (24 h) tiles. None with no requests and no error lines in 24 hours.
    The tiles use the 15-minute rows (the last 15 minutes are not in them yet).
    """
    apps = _app_counts(
        session, groups, MetricTier.QUARTER, now - DAY, with_durations=True
    )
    if not any(item.counts.requests or item.counts.errors for item in apps):
        return None
    busy = [item for item in apps if item.counts.requests >= MIN_REQUESTS]
    return TrafficOverviewOut(
        title="Traffic (24 h)",
        tiles=[
            _requests_tile(apps),
            _server_errors_tile(apps, busy),
            _slowest_tile(busy),
            _error_lines_tile(apps),
        ],
        least_used_label=_least_used(session, groups, now),
    )


def _tile(
    key: str,
    label: str,
    value_label: str,
    worst: App | None = None,
    app_label: str | None = None,
) -> TileOut:
    return TileOut(
        key=key,
        label=label,
        value_label=value_label,
        app_label=app_label,
        path=worst.path if worst is not None else None,
    )


def _requests_tile(apps: Sequence[_AppCounts]) -> TileOut:
    key, label = "requests", "Requests"
    requests = sum(item.counts.requests for item in apps)
    if not requests:
        return _tile(key, label, _number(0))
    most = max(apps, key=lambda item: (item.counts.requests, item.app.label))
    app_label = f"{most.app.label}: {_number(most.counts.requests)}"
    return _tile(key, label, _number(requests), most.app, app_label)


def _server_errors_tile(
    apps: Sequence[_AppCounts], busy: Sequence[_AppCounts]
) -> TileOut:
    key, label = "server_errors", "Server errors"
    total = Counts.total(item.counts for item in apps)
    value = f"{total.server_error_percent:.1f}%" if total.requests else "-"
    if not busy:
        return _tile(key, label, value)
    worst = max(
        busy, key=lambda item: (item.counts.server_error_percent, item.app.label)
    )
    app_label = f"{worst.app.label}: {worst.counts.server_error_percent:.1f}%"
    return _tile(key, label, value, worst.app, app_label)


def _slowest_tile(busy: Sequence[_AppCounts]) -> TileOut:
    key, label = "slowest", "Slowest app (p95)"
    timed = [
        (p95, item.app) for item in busy if (p95 := item.counts.p95_ms) is not None
    ]
    if not timed:
        return _tile(key, label, "-")
    p95, app = max(timed, key=lambda item: (item[0], item[1].label))
    return _tile(key, label, format_ms(p95), app, app.label)


def _error_lines_tile(apps: Sequence[_AppCounts]) -> TileOut:
    key, label = "error_lines", "Error lines"
    errors = sum(item.counts.errors for item in apps)
    if not errors:
        return _tile(key, label, _number(0))
    worst = max(apps, key=lambda item: (item.counts.errors, item.app.label))
    app_label = f"{worst.app.label}: {_number(worst.counts.errors)}"
    return _tile(key, label, _number(errors), worst.app, app_label)


def _least_used(
    session: Session, groups: Sequence[LiveGroup], now: datetime
) -> str | None:
    """The apps with the fewest requests in 30 days (from the 1-hour rows). WT knows only
    the apps that got 1 request or more.
    """
    used = sorted(
        (item.counts.requests, item.app.label)
        for item in _app_counts(session, groups, MetricTier.HOUR, now - MONTH)
        if item.counts.requests
    )
    if len(used) < LEAST_USED_APPS:
        return None
    (first_requests, first), *rest = used[:LEAST_USED_APPS]
    unit = "request" if first_requests == 1 else "requests"
    parts = [f"{first} ({_number(first_requests)} {unit})"]
    parts += [f"{label} ({_number(requests)})" for requests, label in rest]
    return "Least used in 30 days: " + ", ".join(parts)


def traffic_breakdown(
    session: Session, groups: Sequence[LiveGroup], now: datetime
) -> tuple[list[BreakdownSlice], list[BreakdownSlice]]:
    """The Requests and the Errors tabs of Top apps now: the last hour, by app."""
    apps = _app_counts(session, groups, MetricTier.MINUTE, now - HOUR)
    requests = rank_apps(AppMetric(item.app, item.counts.requests) for item in apps)
    errors = rank_apps(
        AppMetric(item.app, item.counts.status_5xx + item.counts.errors)
        for item in apps
    )
    return build_slices(requests, None, _number), build_slices(errors, None, _number)


def container_traffic(
    session: Session, rows: Sequence[Container], alert_names: Collection[str | None]
) -> dict[str, TrafficOut]:
    """The Traffic column of the containers with requests in the last hour or an open
    traffic or log alert (`alert_names`).
    """
    slots = TimeSlots("1h")
    names = {row.id: row.name for row in rows if row.id is not None}
    lines: dict[str, list[float | None]] = {}
    sums: dict[str, Counts] = {}
    for container_id, time, requests, status_5xx in session.exec(
        select(
            LogSample.container_id,
            LogSample.time,
            LogSample.requests,
            LogSample.status_5xx,
        ).where(
            LogSample.tier == slots.tier,
            col(LogSample.time) >= slots.start,
            col(LogSample.time) < slots.end,
            col(LogSample.container_id).in_(names),
            col(LogSample.requests) > 0,
        )
    ):
        name = names[container_id]
        line = lines.setdefault(name, [None] * slots.count)
        line[slots.index(time)] = requests
        total = sums.setdefault(name, Counts())
        total.requests += requests
        total.status_5xx += status_5xx
    result: dict[str, TrafficOut] = {}
    for name in names.values():
        total = sums.get(name)
        has_alert = name in alert_names
        if total is not None:
            short = _rate(total.requests / slots.count)
            label = f"{short} · {total.server_error_percent:.1f}%"
        elif has_alert:
            label = short = "-"
        else:
            continue
        result[name] = TrafficOut(
            label=label,
            short_label=short,
            alert=has_alert,
            requests=lines.get(name, [None] * slots.count),
        )
    return result

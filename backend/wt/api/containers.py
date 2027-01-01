"""Containers API: the list, the detail and the release source."""

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field, field_validator
from sqlmodel import Session, col, select

from wt import clock
from wt.alerts.store import open_traffic_alerts
from wt.api.alert_config import AlertConfigOut, alert_config_out
from wt.api.deps import Ctx, get_container, get_live
from wt.api.health_config import (
    UPTIME_LABELS,
    HealthConfigOut,
    UptimeOut,
    health_config_out,
    uptime_out,
)
from wt.config import load_settings
from wt.db.models import (
    EVENT_MAX_AGE,
    Container,
    Event,
    EventKind,
    RepoCache,
    Severity,
    SummaryStatus,
    Update,
)
from wt.docker.inventory import LiveContainer
from wt.health.uptime import UptimeCheck, UptimeState
from wt.metrics.traffic_overview import TrafficOut, container_traffic
from wt.versions.cache import cache_key, status_cache, status_caches
from wt.versions.rules import Status, container_status
from wt.versions.source import parse_source, release_source
from wt.versions.updates import current_update, current_updates

router = APIRouter(prefix="/containers", tags=["containers"])


class ReleaseSourceIn(BaseModel):
    # A GitHub or Docker Hub URL, or a short form (see release_source). None clears it.
    source: str | None = Field(max_length=500)
    confirmed: bool

    @field_validator("source")
    @classmethod
    def _normalize_source(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = release_source(value)
        if normalized is None:
            raise ValueError("Give a GitHub or Docker Hub URL")
        return normalized


class ReleaseSourceOut(BaseModel):
    name: str
    release_source: str | None
    source_confirmed: bool
    source_summary: str


def source_summary(row: Container) -> str:
    """The release source for the section header, for example "nginx/nginx · confirmed"."""
    if row.release_source is None:
        return "Not set"
    state = "confirmed" if row.source_confirmed else "not confirmed"
    return f"{row.release_source} · {state}"


@router.put("/{name}/release-source")
def put_release_source(name: str, body: ReleaseSourceIn, ctx: Ctx) -> ReleaseSourceOut:
    """Set, confirm or clear the release source. A cleared source stays clear (confirmed)."""
    with Session(ctx.engine) as session:
        row = get_container(session, name)
        row.release_source = body.source
        row.source_confirmed = body.confirmed or body.source is None
        session.commit()
        return ReleaseSourceOut(
            name=row.name,
            release_source=row.release_source,
            source_confirmed=row.source_confirmed,
            source_summary=source_summary(row),
        )


Health = Literal["healthy", "unhealthy", "starting", "none"]
# The health that Docker reports. Any other value: "none".
_DOCKER_HEALTH: dict[str, Health] = {
    "healthy": "healthy",
    "unhealthy": "unhealthy",
    "starting": "starting",
}
# The badge of a container with an uptime check (D1: the uptime check wins).
_UPTIME_HEALTH: dict[UptimeState, Health] = {
    "pending": "starting",
    "up": "healthy",
    "down": "unhealthy",
}


class ContainerOut(BaseModel):
    name: str
    # Docker state: created, running, paused, restarting, removing, exited or dead.
    state: str
    health: Health
    # The health text for the UI.
    health_label: str
    image: str | None
    tag: str | None
    status: Status
    # The status text for the UI.
    status_label: str
    # Why the last check failed, for example "HTTP 500". None if the status is not "error".
    status_detail: str | None
    latest_version: str | None
    # The web page of the latest version (GitHub release or Docker Hub tag). None with
    # no latest version.
    latest_url: str | None
    # The severity of the current update. None with no update.
    severity: Severity | None
    release_source: str | None
    source_confirmed: bool
    # The Traffic column (the last hour). None: no requests and no open traffic alert.
    traffic: TrafficOut | None = None


# The highest update of a group: "critical" if a container has a critical update, else
# "update" if a container has an update, else "none".
UpdateLevel = Literal["none", "update", "critical"]


class GroupOut(BaseModel):
    # The Compose project. None for the group "Other".
    project: str | None
    label: str
    update: UpdateLevel
    # See update_label, unhealthy_label and exited_label. The group header shows them, also
    # when the group is closed.
    update_label: str | None = None
    unhealthy_label: str | None = None
    exited_label: str | None = None
    containers: list[ContainerOut]


def update_level(containers: list[ContainerOut]) -> UpdateLevel:
    if any(item.severity is Severity.CRITICAL for item in containers):
        return "critical"
    if any(item.status is Status.UPDATE for item in containers):
        return "update"
    return "none"


def update_label(containers: list[ContainerOut]) -> str | None:
    """The updates of the highest level, for example "1 critical update" or "2 updates"."""
    critical = sum(item.severity is Severity.CRITICAL for item in containers)
    count = critical or sum(item.status is Status.UPDATE for item in containers)
    if not count:
        return None
    noun = "critical update" if critical else "update"
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def unhealthy_label(healths: Iterable[Health]) -> str | None:
    """The number of unhealthy containers of a group, for example "1 unhealthy"."""
    count = sum(health == "unhealthy" for health in healths)
    return f"{count} unhealthy" if count else None


def exited_label(states: Iterable[str]) -> str | None:
    """The number of exited containers of a group, for example "1 exited"."""
    count = sum(state == "exited" for state in states)
    return f"{count} exited" if count else None


def container_health(
    live: LiveContainer, uptime: UptimeCheck | None
) -> tuple[Health, str]:
    """The health and its text. The uptime check, if there is one, wins.

    Docker keeps the last health of a stopped container, so only a running one has one.
    """
    running = live.state == "running"
    if running and uptime is not None:
        return _UPTIME_HEALTH[uptime.state], UPTIME_LABELS[uptime.state]
    health = _DOCKER_HEALTH.get(live.health, "none") if running else "none"
    return health, health_label(running, health)


def container_out(
    row: Container,
    live: LiveContainer,
    cache: RepoCache | None,
    update: Update | None,
    uptime: UptimeCheck | None,
    traffic: TrafficOut | None = None,
) -> ContainerOut:
    """One container. `cache`: the repo cache of its release source. `update`: its
    current update.
    """
    status = container_status(row.tag, row.release_source, cache)
    health, label = container_health(live, uptime)
    known = status in (Status.UPDATE, Status.UP_TO_DATE)
    latest = cache.latest_tag if cache and known else None
    severity = update.severity if update else None
    return ContainerOut(
        name=row.name,
        state=live.state,
        health=health,
        health_label=label,
        image=row.image,
        tag=row.tag,
        status=status,
        status_label=status_label(status, severity),
        status_detail=cache.error if cache and status is Status.ERROR else None,
        latest_version=latest,
        latest_url=(
            parse_source(row.release_source).release_url(latest)
            if latest and row.release_source
            else None
        ),
        severity=severity,
        release_source=row.release_source,
        source_confirmed=row.source_confirmed,
        traffic=traffic,
    )


def status_label(status: Status, severity: Severity | None) -> str:
    """The update status text. A critical update has its own text, so the UI shows one badge."""
    if status is not Status.UPDATE:
        return status.value
    return "critical update" if severity is Severity.CRITICAL else "update available"


def health_label(running: bool, health: str) -> str:
    """The health text. A container that does not run has no health."""
    if not running:
        return "not running"
    return "no healthcheck" if health == "none" else health


@router.get("")
def list_containers(ctx: Ctx) -> list[GroupOut]:
    """Containers that exist in Docker now and are not excluded, in Compose groups.

    Groups are sorted by label; "Other" (no project) is last. Containers by name.
    """
    with Session(ctx.engine) as session:
        groups = ctx.inventory.live_groups(session)
        caches = status_caches(session)
        rows = [row for group in groups for row, _ in group.members]
        updates = current_updates(session, rows, caches)
        alerts = {alert.container_name for alert in open_traffic_alerts(session)}
        traffic = container_traffic(session, rows, alerts)
        result: list[GroupOut] = []
        for group in groups:
            containers = [
                container_out(
                    row,
                    live,
                    caches.get(cache_key(row.release_source, row.tag)),
                    updates.get(row.name),
                    ctx.health.uptime_status(row.name),
                    traffic.get(row.name),
                )
                for row, live in group.members
            ]
            result.append(
                GroupOut(
                    project=group.project,
                    label=group.label,
                    update=update_level(containers),
                    update_label=update_label(containers),
                    unhealthy_label=unhealthy_label(item.health for item in containers),
                    exited_label=exited_label(item.state for item in containers),
                    containers=containers,
                )
            )
        return result


# The release notes text of an update with no notes (Docker Hub).
NO_NOTES = "Docker Hub has no release notes. See the image page for the changes."


class UpdateOut(BaseModel):
    from_version: str
    to_version: str
    severity: Severity
    # Empty with no LLM result.
    summary: str
    summary_status: SummaryStatus
    severity_reason: str
    # Plain text. The UI must not show it as HTML.
    release_notes: str


# The event text for the UI.
EVENT_LABELS = {
    EventKind.BECAME_UNHEALTHY: "Unhealthy",
    EventKind.RECOVERED_HEALTH: "Healthy again",
    EventKind.RESTART_LOOP: "Restart loop",
    EventKind.RECOVERED_LOOP: "Restart loop stopped",
    EventKind.DOWN: "Down",
    EventKind.UP: "Up again",
    EventKind.CRASHED: "Crashed",
    EventKind.CRASH_RECOVERED: "Runs again",
    EventKind.OUT_OF_MEMORY: "Out of memory",
    EventKind.NOT_STARTED: "Did not start",
    EventKind.CRASH_RESTARTED: "Crashed and started again",
    EventKind.CRASHED_OFTEN: "Crashes often",
    EventKind.CERT_ENDS: "Certificate ends",
    EventKind.VERSION_CHANGED: "New version",
}


def event_label(event: Event) -> str:
    """The event text, with the versions of an update: "New version 1.8.2 → 1.9.0"."""
    label = EVENT_LABELS[event.kind]
    return f"{label} {event.detail}" if event.detail else label


def recent_events(session: Session, row: Container) -> Sequence[Event]:
    """The events of a container that WT keeps, newest first."""
    since = clock.now() - EVENT_MAX_AGE
    return session.exec(
        select(Event)
        .where(Event.container_id == row.id, col(Event.time) >= since)
        .order_by(col(Event.time).desc())
    ).all()


class EventOut(BaseModel):
    kind: EventKind
    label: str
    time: datetime
    # The result of an update, 60 minutes after it, for example "Errors 0.2% → 4.1%".
    # None: no result yet, or another kind.
    impact_label: str | None = None
    # True: the update made the app worse (a red label and marker).
    impact_worse: bool = False


class ContainerDetail(ContainerOut):
    update: UpdateOut | None
    # The health changes and the updates of the last 30 days, newest first.
    events: list[EventOut]
    # The health check overrides, with the options for the UI.
    health_config: HealthConfigOut
    # The uptime check. None: no URL.
    uptime: UptimeOut | None
    # The traffic and log alert settings.
    alert_config: AlertConfigOut
    # The release source and its state, for the section header.
    source_summary: str


def _update_out(update: Update) -> UpdateOut:
    return UpdateOut(
        from_version=update.from_version,
        to_version=update.to_version,
        severity=update.severity,
        summary=update.summary,
        summary_status=update.summary_status,
        severity_reason=update.severity_reason,
        release_notes=update.release_notes or NO_NOTES,
    )


def _event_out(event: Event) -> EventOut:
    return EventOut(
        kind=event.kind,
        label=event_label(event),
        time=event.time,
        impact_label=event.impact_label,
        impact_worse=bool(event.impact_worse),
    )


@router.get("/{name}")
def get_container_detail(name: str, ctx: Ctx) -> ContainerDetail:
    """One container with its current update and its events. 404 if it is not in Docker now."""
    with Session(ctx.engine) as session:
        row, live = get_live(session, ctx.inventory, name)
        cache = status_cache(session, cache_key(row.release_source, row.tag))
        update = current_update(session, row, cache)
        uptime = ctx.health.uptime_status(row.name)
        settings = load_settings(ctx.engine)
        return ContainerDetail(
            **container_out(row, live, cache, update, uptime).model_dump(),
            update=_update_out(update) if update else None,
            events=[_event_out(event) for event in recent_events(session, row)],
            health_config=health_config_out(row, settings),
            uptime=uptime_out(uptime),
            alert_config=alert_config_out(row, settings),
            source_summary=source_summary(row),
        )

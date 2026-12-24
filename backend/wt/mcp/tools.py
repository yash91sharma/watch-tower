"""Curated read-only MCP tools tuned for 7B-32B local models."""

import asyncio
from collections.abc import Callable
from contextlib import aclosing
from datetime import timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlmodel import Session, col, select

from wt import clock
from wt.alerts.monitor import active_alerts
from wt.alerts.traffic import TRAFFIC_KINDS
from wt.api.containers import EVENT_LABELS, NO_NOTES, container_out
from wt.api.metrics import vm_out
from wt.context import AppContext
from wt.db import LOCAL_HOST_ID, find_container
from wt.db.models import (
    EVENT_MAX_AGE,
    Container,
    Event,
    NotificationKind,
    RepoCache,
    ResourceAlert,
    Severity,
    Update,
)
from wt.docker.inventory import LiveContainer, LiveGroup
from wt.docker.logs import LogLine
from wt.docker.types import ContainerNotFoundError, DockerUnavailableError
from wt.logs.counts import format_ms, percentile
from wt.mcp.protocol import ToolDef, ToolError, ToolHandler
from wt.mcp.redact import (
    DEFAULT_LOG_LINES,
    MAX_FETCH_LINES,
    MAX_LOG_LINES,
    UNTRUSTED_LOGS_NOTE,
    LogStream,
    prepare_logs,
)
from wt.mcp.summarize import (
    suggest_containers,
    summarize_container_range,
    summarize_vm_range,
)
from wt.metrics.breakdown import build_breakdown
from wt.metrics.calc import cores_used
from wt.metrics.history import RANGE_DEFS, RangeKey, TimeSlots
from wt.metrics.labels import (
    bytes_label,
    cpu_label,
    disk_io_label,
    network_label,
    used_of_label,
)
from wt.metrics.traffic import top_error_types
from wt.metrics.traffic_overview import TrafficSums, traffic_sums
from wt.notify.history import count_unread_notifications, list_notifications
from wt.versions.cache import cache_key, status_cache, status_caches
from wt.versions.check import read_check_status
from wt.versions.rules import Status
from wt.versions.updates import current_update, current_updates

MAX_RELEASE_NOTES_CHARS = 3000
MAX_MCP_LOG_READS = 4


class _ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EmptyArgs(_ToolArgs):
    pass


class ListContainersArgs(_ToolArgs):
    project: str | None = Field(
        default=None, description="Compose project name filter."
    )
    state: Literal["all", "running", "stopped"] = Field(
        default="all", description="Filter by container run state."
    )
    health: Literal["all", "healthy", "unhealthy", "starting", "none"] = Field(
        default="all",
        description="Filter by health: the uptime check if the container has one, else the Docker health.",
    )
    has_update: bool | None = Field(
        default=None, description="True to show only containers with updates."
    )


class ContainerDetailArgs(_ToolArgs):
    name: str = Field(min_length=1, max_length=128, description="Exact container name.")
    include_release_notes: bool = Field(
        default=False,
        description="Set true to include truncated release notes text.",
    )


class MetricsSummaryArgs(_ToolArgs):
    range: RangeKey = Field(
        default="24h", description="Time window: 1h, 6h, 24h, 7d, or 30d."
    )
    container: str | None = Field(
        default=None,
        description="Optional container name. Omit for whole-VM summary.",
    )


class ListUpdatesArgs(_ToolArgs):
    severity: Literal["all", "critical", "normal"] = Field(
        default="all", description="Filter updates by severity."
    )


class ListAlertsArgs(_ToolArgs):
    status: Literal["active", "resolved", "all"] = Field(
        default="active", description="Show active, resolved, or all alerts."
    )
    limit: int = Field(
        default=20, ge=1, le=50, description="Maximum alert rows to return."
    )


class ListNotificationsArgs(_ToolArgs):
    kind: Literal["all", "alert", "health", "update", "custom"] = Field(
        default="all", description="Notification source filter."
    )
    unread_only: bool = Field(
        default=False, description="True to show only unread notifications."
    )
    limit: int = Field(
        default=20, ge=1, le=50, description="Maximum notifications to return."
    )


class TrafficSummaryArgs(_ToolArgs):
    range: RangeKey = Field(
        default="24h", description="Time window: 1h, 6h, 24h, 7d, or 30d."
    )


class ErrorTypesArgs(_ToolArgs):
    name: str = Field(min_length=1, max_length=128, description="Exact container name.")
    range: RangeKey = Field(
        default="24h", description="Time window: 1h, 6h, 24h, 7d, or 30d."
    )


class ContainerLogsArgs(_ToolArgs):
    name: str = Field(min_length=1, max_length=128, description="Exact container name.")
    lines: int = Field(
        default=DEFAULT_LOG_LINES,
        ge=1,
        le=MAX_LOG_LINES,
        description="Number of newest matching lines (max 200).",
    )
    since_minutes: int | None = Field(
        default=None,
        ge=1,
        le=10_080,
        description="Optional lookback window in minutes (up to 7 days).",
    )
    stream: LogStream = Field(
        default="all", description="Filter by stdout, stderr, or all."
    )
    filter: str | None = Field(
        default=None,
        max_length=120,
        description="Optional case-insensitive substring filter.",
    )


def _sync_tool[A: BaseModel](
    model: type[A], fn: Callable[[AppContext, A], dict[str, Any]]
) -> ToolHandler:
    async def handler(ctx: AppContext, args: BaseModel) -> dict[str, Any]:
        assert isinstance(args, model)  # noqa: S101
        return await asyncio.to_thread(fn, ctx, args)

    return handler


def _find_live(
    session: Session, ctx: AppContext, name: str
) -> tuple[Container, LiveContainer]:
    """Look up one live enabled container by exact name, or raise ToolError with hints."""
    live = ctx.inventory.get(name)
    row = find_container(session, name) if live is not None else None
    if live is not None and row is not None and row.enabled:
        return row, live
    live_names = [item.name for item, _ in ctx.inventory.live_rows(session)]
    raise _not_found_error(name, live_names)


def _not_found_error(name: str, live_names: list[str]) -> ToolError:
    suggestions = suggest_containers(name, live_names)
    if suggestions:
        joined = ", ".join(suggestions)
        return ToolError(
            f"Container '{name}' was not found. Closest matches: {joined}. "
            "Call list_containers to see all container names."
        )
    return ToolError(
        f"Container '{name}' was not found. "
        "Call list_containers to see all container names."
    )


def _load_live_state(
    session: Session, ctx: AppContext
) -> tuple[list[LiveGroup], dict[str, RepoCache], dict[str, Update]]:
    groups = ctx.inventory.live_groups(session)
    caches = status_caches(session)
    rows = [row for group in groups for row, _ in group.members]
    return groups, caches, current_updates(session, rows, caches)


def _overview_sync(ctx: AppContext, _args: EmptyArgs) -> dict[str, Any]:
    with Session(ctx.engine) as session:
        groups, caches, updates = _load_live_state(session, ctx)
        alerts = active_alerts(session)
        unread_count = count_unread_notifications(session)
        unhealthy: list[str] = []
        stopped: list[str] = []
        critical_updates: list[dict[str, str]] = []
        update_count = running = total_containers = apps = 0
        for group in groups:
            apps += 1 if group.project is not None else len(group.members)
            for row, live in group.members:
                total_containers += 1
                item = container_out(
                    row,
                    live,
                    caches,
                    updates.get(row.name),
                    ctx.health.uptime_status(row.name),
                )
                if live.state == "running":
                    running += 1
                    if item.health == "unhealthy":
                        unhealthy.append(row.name)
                else:
                    stopped.append(row.name)
                if item.status is Status.UPDATE:
                    update_count += 1
                    if item.severity is Severity.CRITICAL and item.latest_version:
                        critical_updates.append(
                            {
                                "container": row.name,
                                "from": row.tag or "-",
                                "to": item.latest_version,
                            }
                        )
    vm = vm_out(ctx.sampler)
    breakdown = build_breakdown(groups, ctx.sampler, ctx.sampler.cores)
    return {
        "docker_connected": ctx.docker_state.connected,
        "vm": vm.model_dump() if vm is not None else None,
        "counts": {
            "apps": apps,
            "containers_running": running,
            "containers_total": total_containers,
            "unhealthy": len(unhealthy),
            "stopped": len(stopped),
            "updates": update_count,
            "critical_updates": len(critical_updates),
            "active_alerts": len(alerts),
            "unread_notifications": unread_count,
        },
        "problems": {
            "active_alerts": [
                {
                    "title": alert.title,
                    "severity": alert.severity.value,
                    "app": alert.app_label,
                    "container": alert.container_name,
                    "message": alert.message,
                }
                for alert in alerts
            ],
            "unhealthy_containers": unhealthy,
            "stopped_containers": stopped,
            "critical_updates": critical_updates,
        },
        "top_apps": {
            key: [
                {"label": s.label, "value": s.value_label, "share": s.share_percent}
                for s in getattr(breakdown, key)
            ]
            for key in ("cpu", "memory", "disk_io")
        },
    }


def _list_containers_sync(ctx: AppContext, args: ListContainersArgs) -> dict[str, Any]:
    project_filter = args.project.lower() if args.project else None
    with Session(ctx.engine) as session:
        groups, caches, updates = _load_live_state(session, ctx)
        items: list[dict[str, Any]] = []
        for group in groups:
            if project_filter is not None and group.label.lower() != project_filter:
                continue
            for row, live in group.members:
                out = container_out(
                    row,
                    live,
                    caches,
                    updates.get(row.name),
                    ctx.health.uptime_status(row.name),
                )
                if args.state == "running" and out.state != "running":
                    continue
                if args.state == "stopped" and out.state == "running":
                    continue
                if args.health != "all" and out.health != args.health:
                    continue
                has_upd = out.status is Status.UPDATE
                if args.has_update is not None and has_upd != args.has_update:
                    continue
                usage = ctx.sampler.containers.get(row.name)
                cpu = (
                    cpu_label(
                        usage.cpu_percent, cores_used(usage.cpu_percent, usage.cpus)
                    )
                    if usage is not None
                    else "-"
                )
                mem = bytes_label(usage.mem_used) if usage is not None else "-"
                items.append(
                    {
                        "name": out.name,
                        "project": group.label,
                        "state": out.state,
                        "health": out.health_label,
                        "image": out.image,
                        "tag": out.tag,
                        "status": out.status_label,
                        "latest_version": out.latest_version,
                        "severity": out.severity.value if out.severity else None,
                        "cpu": cpu,
                        "memory": mem,
                    }
                )
    return {"count": len(items), "containers": items}


def _container_detail_sync(
    ctx: AppContext, args: ContainerDetailArgs
) -> dict[str, Any]:
    with Session(ctx.engine) as session:
        row, live = _find_live(session, ctx, args.name)
        key = cache_key(row.release_source, row.tag)
        cache = status_cache(session, key)
        caches = {key: cache} if cache is not None else {}
        update = current_update(session, row, cache)
        out = container_out(
            row, live, caches, update, ctx.health.uptime_status(row.name)
        )
        since = clock.now() - EVENT_MAX_AGE
        events = session.exec(
            select(Event)
            .where(Event.container_id == row.id, col(Event.time) >= since)
            .order_by(col(Event.time).desc())
        ).all()
    usage = ctx.sampler.containers.get(row.name)
    metrics = (
        {
            "cpu": cpu_label(
                usage.cpu_percent, cores_used(usage.cpu_percent, usage.cpus)
            ),
            "memory": used_of_label(usage.mem_used, usage.mem_limit),
            "network": network_label(usage.net_rx_bps, usage.net_tx_bps),
            "disk_io": disk_io_label(usage.disk_read_bps, usage.disk_write_bps),
        }
        if usage is not None
        else None
    )
    update_dict: dict[str, Any] | None = None
    if update is not None:
        update_dict = {
            "from_version": update.from_version,
            "to_version": update.to_version,
            "severity": update.severity.value,
            "severity_reason": update.severity_reason,
            "summary": update.summary,
            "latest_url": out.latest_url,
        }
        if args.include_release_notes:
            raw_notes = update.release_notes or NO_NOTES
            if len(raw_notes) > MAX_RELEASE_NOTES_CHARS:
                raw_notes = f"{raw_notes[:MAX_RELEASE_NOTES_CHARS]}..."
            update_dict["release_notes"] = raw_notes
    return {
        "name": out.name,
        "project": row.compose_project or "Other",
        "state": out.state,
        "health": out.health_label,
        "image": out.image,
        "tag": out.tag,
        "status": out.status_label,
        "release_source": out.release_source,
        "metrics": metrics,
        "update": update_dict,
        "events": [
            {
                "kind": event.kind.value,
                "label": EVENT_LABELS[event.kind],
                "time": event.time.isoformat(),
            }
            for event in events
        ],
    }


def _metrics_summary_sync(ctx: AppContext, args: MetricsSummaryArgs) -> dict[str, Any]:
    with Session(ctx.engine) as session:
        if args.container is None:
            return summarize_vm_range(session, args.range)
        row, _ = _find_live(session, ctx, args.container)
        assert row.id is not None  # noqa: S101
        return summarize_container_range(session, row.id, row.name, args.range)


def _list_updates_sync(ctx: AppContext, args: ListUpdatesArgs) -> dict[str, Any]:
    with Session(ctx.engine) as session:
        check_status = read_check_status(session)
        groups, caches, updates = _load_live_state(session, ctx)
        items: list[dict[str, Any]] = []
        for group in groups:
            for row, live in group.members:
                upd = updates.get(row.name)
                if upd is None:
                    continue
                if args.severity != "all" and upd.severity.value != args.severity:
                    continue
                out = container_out(
                    row, live, caches, upd, ctx.health.uptime_status(row.name)
                )
                items.append(
                    {
                        "container": row.name,
                        "project": group.label,
                        "from_version": upd.from_version,
                        "to_version": upd.to_version,
                        "severity": upd.severity.value,
                        "severity_reason": upd.severity_reason,
                        "summary": upd.summary,
                        "latest_url": out.latest_url,
                    }
                )
    return {
        "check_running": ctx.checker.running,
        "last_check_at": (
            check_status.last_run.isoformat() if check_status.last_run else None
        ),
        "count": len(items),
        "updates": items,
    }


def _list_alerts_sync(ctx: AppContext, args: ListAlertsArgs) -> dict[str, Any]:
    with Session(ctx.engine) as session:
        if args.status == "active":
            rows = active_alerts(session)[: args.limit]
        else:
            stmt = select(ResourceAlert).where(ResourceAlert.host_id == LOCAL_HOST_ID)
            if args.status == "resolved":
                stmt = stmt.where(col(ResourceAlert.resolved_at).is_not(None))
            rows = session.exec(
                stmt.order_by(col(ResourceAlert.started_at).desc()).limit(args.limit)
            ).all()
    return {
        "count": len(rows),
        "alerts": [
            {
                "id": row.id,
                "kind": row.kind.value,
                "severity": row.severity.value,
                "trigger": row.trigger.value,
                "active": row.resolved_at is None,
                "title": row.title,
                "message": row.message,
                "detail": row.detail,
                "app": row.app_label,
                "container": row.container_name,
                "started_at": row.started_at.isoformat(),
                "resolved_at": row.resolved_at.isoformat() if row.resolved_at else None,
            }
            for row in rows
        ],
    }


def _list_notifications_sync(
    ctx: AppContext, args: ListNotificationsArgs
) -> dict[str, Any]:
    unread, filtered = list_notifications(
        ctx.engine,
        kind=NotificationKind(args.kind) if args.kind != "all" else None,
        unread_only=args.unread_only,
        limit=args.limit,
    )
    return {
        "unread_count": unread,
        "count": len(filtered),
        "notifications": [
            {
                "id": row.id,
                "kind": row.kind.value,
                "priority": row.priority.value,
                "title": row.title,
                "body": row.body,
                "created_at": row.created_at.isoformat(),
                "read": row.read_at is not None,
            }
            for row in filtered
        ],
    }


def _traffic_summary_sync(ctx: AppContext, args: TrafficSummaryArgs) -> dict[str, Any]:
    _, length, tier = RANGE_DEFS[args.range]
    with Session(ctx.engine) as session:
        groups = ctx.inventory.live_groups(session)
        rows = [row for group in groups for row, _ in group.members]
        names = {row.id: row.name for row in rows if row.id is not None}
        sums = traffic_sums(session, list(names), tier, clock.now() - length, True)
        alerts: dict[str, list[str]] = {}
        for alert in session.exec(
            select(ResourceAlert).where(
                col(ResourceAlert.resolved_at).is_(None),
                col(ResourceAlert.kind).in_(TRAFFIC_KINDS),
            )
        ):
            alerts.setdefault(alert.container_name or "", []).append(alert.title)
    items: list[dict[str, Any]] = []
    for container_id, name in names.items():
        item = sums.get(container_id, TrafficSums())
        if not (item.requests or item.errors or item.failed_logins or name in alerts):
            continue
        p95 = percentile(item.durations, 0.95)
        items.append(
            {
                "name": name,
                "requests": item.requests,
                "server_errors": item.status_5xx,
                "server_error_percent": (
                    round(item.status_5xx / item.requests * 100, 1)
                    if item.requests
                    else None
                ),
                "p95": format_ms(p95) if p95 is not None else None,
                "error_lines": item.errors,
                "failed_logins": item.failed_logins,
                "open_alerts": alerts.get(name, []),
            }
        )
    items.sort(key=lambda item: (-item["requests"], item["name"]))
    return {
        "range": args.range,
        "access_log": ctx.logs.access_log_label(),
        "containers": items,
    }


def _error_types_sync(ctx: AppContext, args: ErrorTypesArgs) -> dict[str, Any]:
    with Session(ctx.engine) as session:
        row, _ = _find_live(session, ctx, args.name)
        assert row.id is not None  # noqa: S101
        types = top_error_types(
            session, row.id, row.name, TimeSlots(args.range), clock.now()
        )
    return {
        "container": row.name,
        "range": args.range,
        "untrusted_data": True,
        "note": UNTRUSTED_LOGS_NOTE,
        "error_types": [
            item.model_dump(mode="json", exclude={"logs_path"}) for item in types
        ],
    }


def _live_docker_id(ctx: AppContext, name: str) -> str:
    with Session(ctx.engine) as session:
        _, live = _find_live(session, ctx, name)
        return live.docker_id


async def _tool_container_logs(ctx: AppContext, args: BaseModel) -> dict[str, Any]:
    assert isinstance(args, ContainerLogsArgs)  # noqa: S101
    docker_id = await asyncio.to_thread(_live_docker_id, ctx, args.name)
    if len(ctx.active_mcp_log_reads) >= MAX_MCP_LOG_READS:
        raise ToolError("Too many log reads are running now. Try again shortly.")
    slot = object()
    ctx.active_mcp_log_reads.add(slot)
    since = (
        clock.now() - timedelta(minutes=args.since_minutes)
        if args.since_minutes is not None
        else None
    )
    tail = (
        MAX_FETCH_LINES
        if (args.filter or args.stream != "all")
        else min(args.lines + 1, MAX_FETCH_LINES)
    )
    docker = ctx.docker_factory()
    raw_lines: list[LogLine] = []
    try:
        async with aclosing(docker.logs(docker_id, tail, since, False)) as stream:
            async for line in stream:
                raw_lines.append(line)
                if len(raw_lines) >= MAX_FETCH_LINES:
                    break
    except ContainerNotFoundError, DockerUnavailableError:
        raise ToolError(
            f"Cannot read logs for '{args.name}' right now. Docker may be unavailable."
        ) from None
    finally:
        await docker.close()
        ctx.active_mcp_log_reads.discard(slot)

    prepared = await asyncio.to_thread(
        prepare_logs,
        raw_lines,
        max_lines=args.lines,
        stream=args.stream,
        text_filter=args.filter,
    )
    return {
        "container": args.name,
        "returned_lines": prepared.returned_lines,
        "truncated": prepared.truncated,
        "redacted_count": prepared.redacted_count,
        "untrusted_data": True,
        "note": UNTRUSTED_LOGS_NOTE,
        "lines": prepared.lines,
    }


MCP_TOOLS: tuple[ToolDef, ...] = (
    ToolDef(
        name="get_homelab_overview",
        title="Home-Lab Overview",
        description=(
            "Get a full status snapshot: VM CPU, RAM, disk, load, uptime, container counts, "
            "active alerts, unhealthy/stopped containers, critical updates, and top apps."
        ),
        input_model=EmptyArgs,
        requires_logs=False,
        handler=_sync_tool(EmptyArgs, _overview_sync),
    ),
    ToolDef(
        name="list_containers",
        title="List Containers",
        description=(
            "List watched Docker containers with state, health, update status, and live CPU/RAM. "
            "Filter by project, state, health, or has_update."
        ),
        input_model=ListContainersArgs,
        requires_logs=False,
        handler=_sync_tool(ListContainersArgs, _list_containers_sync),
    ),
    ToolDef(
        name="get_container_detail",
        title="Container Detail",
        description=(
            "Inspect one container by exact name: state, health, live metrics, update summary, "
            "and 7-day health events."
        ),
        input_model=ContainerDetailArgs,
        requires_logs=False,
        handler=_sync_tool(ContainerDetailArgs, _container_detail_sync),
    ),
    ToolDef(
        name="get_metrics_summary",
        title="Metrics Summary",
        description=(
            "Get pre-computed min, avg, p95, max, and peak time for VM or one container "
            "over 1h, 6h, 24h, 7d, or 30d."
        ),
        input_model=MetricsSummaryArgs,
        requires_logs=False,
        handler=_sync_tool(MetricsSummaryArgs, _metrics_summary_sync),
    ),
    ToolDef(
        name="list_updates",
        title="List Updates",
        description="List containers with available updates, severity, summary, and release link.",
        input_model=ListUpdatesArgs,
        requires_logs=False,
        handler=_sync_tool(ListUpdatesArgs, _list_updates_sync),
    ),
    ToolDef(
        name="list_alerts",
        title="List Resource Alerts",
        description="List active or resolved VM and container resource anomaly alerts (last 30 days).",
        input_model=ListAlertsArgs,
        requires_logs=False,
        handler=_sync_tool(ListAlertsArgs, _list_alerts_sync),
    ),
    ToolDef(
        name="list_notifications",
        title="List Notifications",
        description="List recent Watch Tower notifications (alerts, health, updates, custom) and unread count.",
        input_model=ListNotificationsArgs,
        requires_logs=False,
        handler=_sync_tool(ListNotificationsArgs, _list_notifications_sync),
    ),
    ToolDef(
        name="get_traffic_summary",
        title="Traffic Summary",
        description=(
            "Get the requests, server errors (5xx), p95 response time, error log lines, "
            "failed logins (401/403) and open traffic alerts of each container."
        ),
        input_model=TrafficSummaryArgs,
        requires_logs=False,
        handler=_sync_tool(TrafficSummaryArgs, _traffic_summary_sync),
    ),
    ToolDef(
        name="list_error_types",
        title="List Error Types",
        description=(
            "List the top 20 error types of one container: masked error log lines and "
            "failed requests, with count, first and last seen (untrusted data)."
        ),
        input_model=ErrorTypesArgs,
        requires_logs=True,
        handler=_sync_tool(ErrorTypesArgs, _error_types_sync),
    ),
    ToolDef(
        name="get_container_logs",
        title="Container Logs",
        description=(
            "Read recent stdout/stderr log lines for one container (max 200 lines / 12 KB, "
            "secrets redacted, untrusted data)."
        ),
        input_model=ContainerLogsArgs,
        requires_logs=True,
        handler=_tool_container_logs,
    ),
)

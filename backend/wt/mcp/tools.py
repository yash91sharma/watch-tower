"""Curated read-only MCP tools tuned for 7B-32B local models."""

import asyncio
from collections.abc import Callable, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from pydantic import BaseModel
from sqlmodel import Session, col, select

from wt import clock
from wt.alerts.store import active_alerts, open_traffic_alerts
from wt.api.containers import (
    EVENT_LABELS,
    NO_NOTES,
    ContainerOut,
    container_out,
    recent_events,
)
from wt.api.metrics import container_usage, vm_out
from wt.context import AppContext
from wt.db import LOCAL_HOST_ID, find_container
from wt.db.models import (
    Container,
    NotificationKind,
    ResourceAlert,
    Severity,
    Update,
)
from wt.docker.inventory import LiveContainer, LiveGroup
from wt.docker.logs import LogLine
from wt.docker.parse import group_label
from wt.docker.types import ContainerNotFoundError, DockerUnavailableError
from wt.logs.counts import Counts, format_ms
from wt.mcp.args import (
    ContainerDetailArgs,
    ContainerLogsArgs,
    EmptyArgs,
    ErrorTypesArgs,
    ListAlertsArgs,
    ListContainersArgs,
    ListNotificationsArgs,
    ListUpdatesArgs,
    MetricsSummaryArgs,
    TrafficSummaryArgs,
)
from wt.mcp.log_lines import MAX_FETCH_LINES, UNTRUSTED_LOGS_NOTE, prepare_logs
from wt.mcp.protocol import ToolDef, ToolError, ToolHandler
from wt.mcp.summarize import (
    suggest_containers,
    summarize_container_range,
    summarize_vm_range,
)
from wt.metrics.breakdown import BreakdownSlice, build_breakdown
from wt.metrics.history import CHART_RANGES, TimeSlots
from wt.metrics.traffic import top_error_types
from wt.metrics.traffic_overview import traffic_sums
from wt.notify.history import count_unread_notifications, list_notifications
from wt.versions.cache import cache_key, status_cache, status_caches
from wt.versions.check import read_check_status
from wt.versions.rules import Status
from wt.versions.updates import current_update, current_updates

MAX_RELEASE_NOTES_CHARS = 3000
MAX_MCP_LOG_READS = 4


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


@dataclass(frozen=True)
class _LiveContainer:
    """A container that exists in Docker now, with its status and its current update."""

    row: Container
    project: str
    out: ContainerOut
    update: Update | None


def _live_containers(
    session: Session, ctx: AppContext, groups: Sequence[LiveGroup]
) -> list[_LiveContainer]:
    caches = status_caches(session)
    rows = [row for group in groups for row, _ in group.members]
    updates = current_updates(session, rows, caches)
    return [
        _LiveContainer(
            row=row,
            project=group.label,
            out=container_out(
                row,
                live,
                caches.get(cache_key(row.release_source, row.tag)),
                updates.get(row.name),
                ctx.health.uptime_status(row.name),
            ),
            update=updates.get(row.name),
        )
        for group in groups
        for row, live in group.members
    ]


def _overview_sync(ctx: AppContext, _args: EmptyArgs) -> dict[str, Any]:
    with Session(ctx.engine) as session:
        groups = ctx.inventory.live_groups(session)
        outs = [item.out for item in _live_containers(session, ctx, groups)]
        alerts = active_alerts(session)
        unread_count = count_unread_notifications(session)
    running = [out for out in outs if out.state == "running"]
    stopped = [out.name for out in outs if out.state != "running"]
    unhealthy = [out.name for out in running if out.health == "unhealthy"]
    updates = [out for out in outs if out.status is Status.UPDATE]
    critical_updates = [
        {"container": out.name, "from": out.tag or "-", "to": out.latest_version}
        for out in updates
        if out.severity is Severity.CRITICAL and out.latest_version
    ]
    vm = vm_out(ctx.sampler)
    breakdown = build_breakdown(groups, ctx.sampler, ctx.sampler.cores)
    return {
        "docker_connected": ctx.docker_state.connected,
        "vm": vm.model_dump() if vm is not None else None,
        "counts": {
            "apps": sum(group.app_count for group in groups),
            "containers_running": len(running),
            "containers_total": len(outs),
            "unhealthy": len(unhealthy),
            "stopped": len(stopped),
            "updates": len(updates),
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
            "cpu": _slices(breakdown.cpu),
            "memory": _slices(breakdown.memory),
            "disk_io": _slices(breakdown.disk_io),
        },
    }


def _slices(slices: Sequence[BreakdownSlice]) -> list[dict[str, Any]]:
    return [
        {"label": item.label, "value": item.value_label, "share": item.share_percent}
        for item in slices
    ]


def _matches(item: _LiveContainer, args: ListContainersArgs) -> bool:
    out = item.out
    return (
        (not args.project or item.project.lower() == args.project.lower())
        and (
            args.state == "all" or (args.state == "running") == (out.state == "running")
        )
        and (args.health == "all" or out.health == args.health)
        and (
            args.has_update is None or args.has_update == (out.status is Status.UPDATE)
        )
    )


def _list_containers_sync(ctx: AppContext, args: ListContainersArgs) -> dict[str, Any]:
    with Session(ctx.engine) as session:
        groups = ctx.inventory.live_groups(session)
        found = [
            item
            for item in _live_containers(session, ctx, groups)
            if _matches(item, args)
        ]
    items: list[dict[str, Any]] = []
    for item in found:
        out = item.out
        usage = container_usage(
            out.name,
            out.state,
            (out.health, out.health_label),
            ctx.sampler.containers.get(out.name),
        )
        items.append(
            {
                "name": out.name,
                "project": item.project,
                "state": out.state,
                "health": out.health_label,
                "image": out.image,
                "tag": out.tag,
                "status": out.status_label,
                "latest_version": out.latest_version,
                "severity": out.severity.value if out.severity else None,
                "cpu": usage.cpu_label,
                "memory": usage.mem_used_label,
            }
        )
    return {"count": len(items), "containers": items}


def _container_detail_sync(
    ctx: AppContext, args: ContainerDetailArgs
) -> dict[str, Any]:
    with Session(ctx.engine) as session:
        row, live = _find_live(session, ctx, args.name)
        cache = status_cache(session, cache_key(row.release_source, row.tag))
        update = current_update(session, row, cache)
        out = container_out(
            row, live, cache, update, ctx.health.uptime_status(row.name)
        )
        events = recent_events(session, row)
    values = ctx.sampler.containers.get(row.name)
    usage = container_usage(
        row.name, live.state, (out.health, out.health_label), values
    )
    metrics = {
        "cpu": usage.cpu_label,
        "memory": usage.mem_label,
        "network": usage.network_label,
        "disk_io": usage.disk_io_label,
    }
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
            notes = update.release_notes or NO_NOTES
            if len(notes) > MAX_RELEASE_NOTES_CHARS:
                notes = f"{notes[:MAX_RELEASE_NOTES_CHARS]}..."
            update_dict["release_notes"] = notes
    return {
        "name": out.name,
        "project": group_label(row.compose_project),
        "state": out.state,
        "health": out.health_label,
        "image": out.image,
        "tag": out.tag,
        "status": out.status_label,
        "release_source": out.release_source,
        "metrics": metrics if values is not None else None,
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
        groups = ctx.inventory.live_groups(session)
        containers = _live_containers(session, ctx, groups)
    items = [
        {
            "container": item.row.name,
            "project": item.project,
            "from_version": update.from_version,
            "to_version": update.to_version,
            "severity": update.severity.value,
            "severity_reason": update.severity_reason,
            "summary": update.summary,
            "latest_url": item.out.latest_url,
        }
        for item in containers
        if (update := item.update) is not None
        and args.severity in ("all", update.severity.value)
    ]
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
    chart_range = CHART_RANGES[args.range]
    with Session(ctx.engine) as session:
        names = {
            row.id: row.name
            for row, _ in ctx.inventory.live_rows(session)
            if row.id is not None
        }
        start = clock.now() - chart_range.length
        sums = traffic_sums(session, names, chart_range.tier, start)
        alerts: dict[str, list[str]] = {}
        for alert in open_traffic_alerts(session):
            alerts.setdefault(alert.container_name or "", []).append(alert.title)
    items: list[dict[str, Any]] = []
    for container_id, name in names.items():
        counts = sums.get(container_id, Counts())
        if not (
            counts.requests or counts.errors or counts.failed_logins or name in alerts
        ):
            continue
        items.append(
            {
                "name": name,
                "requests": counts.requests,
                "server_errors": counts.status_5xx,
                "server_error_percent": (
                    round(counts.server_error_percent, 1) if counts.requests else None
                ),
                "p95": format_ms(counts.p95_ms) if counts.p95_ms is not None else None,
                "error_lines": counts.errors,
                "failed_logins": counts.failed_logins,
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
            "Get the requests, server errors (5xx), p95 response time (without uploads "
            "above 1 MB), error log lines, failed logins (401/403) and open traffic "
            "alerts of each container."
        ),
        input_model=TrafficSummaryArgs,
        requires_logs=False,
        handler=_sync_tool(TrafficSummaryArgs, _traffic_summary_sync),
    ),
    ToolDef(
        name="list_error_types",
        title="List Error Types",
        description=(
            "List the top 20 error types of one container: grouped error log lines and "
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
            "untrusted data)."
        ),
        input_model=ContainerLogsArgs,
        requires_logs=True,
        handler=_tool_container_logs,
    ),
)

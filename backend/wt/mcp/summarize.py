"""Historical metric statistics and fuzzy container-name hints for MCP tools."""

import difflib
import math
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy import select as sa_select
from sqlmodel import Session, col

from wt.db import LOCAL_HOST_ID
from wt.db.models import Container, ContainerSample, VmSample
from wt.metrics.calc import disk_io_bps
from wt.metrics.history import RangeKey, TimeSlots
from wt.metrics.labels import bytes_label, rate_label
from wt.metrics.store import select_samples

TOP_APPS_LIMIT = 5


class MetricStats(BaseModel):
    """Compact summary statistics for one metric time series."""

    min: float
    avg: float
    p95: float
    max: float
    peak_time: str
    latest: float
    sample_count: int


def summarize_series(
    points: Sequence[tuple[datetime, float | None]], *, decimals: int = 1
) -> MetricStats | None:
    """Compute min, avg, p95, max, peak_time, and latest for non-null points."""
    values: list[float] = []
    peak_ts: datetime | None = None
    peak_val = 0.0
    total_val = 0.0
    for ts, val in points:
        if val is None:
            continue
        if peak_ts is None or val > peak_val:
            peak_ts, peak_val = ts, val
        values.append(val)
        total_val += val
    if peak_ts is None:
        return None
    ordered = sorted(values)
    p95_idx = min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)
    return MetricStats(
        min=round(ordered[0], decimals),
        avg=round(total_val / len(values), decimals),
        p95=round(ordered[p95_idx], decimals),
        max=round(peak_val, decimals),
        peak_time=peak_ts.isoformat(),
        latest=round(values[-1], decimals),
        sample_count=len(values),
    )


def _stats_dict(stats: MetricStats | None) -> dict[str, Any] | None:
    return None if stats is None else stats.model_dump()


def _pct(part: int, whole: int) -> float | None:
    return (part / whole * 100.0) if whole > 0 else None


def _net_total(rx: float | None, tx: float | None) -> float | None:
    if rx is None and tx is None:
        return None
    return (rx or 0.0) + (tx or 0.0)


def _avg_max(values: Iterable[float | None]) -> tuple[float, float] | None:
    """Compute `(avg, max)` over non-null values in one pass without sorting."""
    count = 0
    total_val = 0.0
    peak = 0.0
    for val in values:
        if val is None:
            continue
        total_val += val
        if count == 0 or val > peak:
            peak = val
        count += 1
    return (total_val / count, peak) if count else None


def _top_apps_in_range(
    session: Session, slots: TimeSlots
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Top apps by average CPU % and memory bytes over `slots` (enabled containers only)."""
    app_expr = func.coalesce(col(Container.compose_project), col(Container.name)).label(
        "app"
    )
    per_slot = (
        sa_select(
            app_expr,
            func.sum(col(ContainerSample.cpu_percent)).label("cpu"),
            func.sum(col(ContainerSample.mem_used)).label("mem"),
        )
        .join(Container, col(Container.id) == col(ContainerSample.container_id))
        .where(
            col(Container.host_id) == LOCAL_HOST_ID,
            col(Container.enabled).is_(True),
            col(ContainerSample.tier) == slots.tier,
            col(ContainerSample.time) >= slots.start,
            col(ContainerSample.time) < slots.end,
        )
        .group_by(app_expr, col(ContainerSample.time))
        .subquery()
    )
    rows = (
        session.connection()
        .execute(
            sa_select(
                per_slot.c.app,
                func.avg(per_slot.c.cpu),
                func.max(per_slot.c.cpu),
                func.avg(per_slot.c.mem),
                func.max(per_slot.c.mem),
            ).group_by(per_slot.c.app)
        )
        .all()
    )

    cpu_items: list[dict[str, Any]] = []
    mem_items: list[tuple[float, str, dict[str, Any]]] = []
    for app, avg_cpu, max_cpu, avg_mem, max_mem in rows:
        app_name = str(app)
        if avg_cpu is not None and max_cpu is not None:
            cpu_items.append(
                {
                    "app": app_name,
                    "avg_cpu_percent": round(float(avg_cpu), 1),
                    "max_cpu_percent": round(float(max_cpu), 1),
                }
            )
        avg_mem_f = float(avg_mem)
        mem_items.append(
            (
                avg_mem_f,
                app_name,
                {
                    "app": app_name,
                    "avg_memory": bytes_label(round(avg_mem_f)),
                    "max_memory": bytes_label(int(max_mem)),
                },
            )
        )

    cpu_items.sort(key=lambda item: (-float(item["avg_cpu_percent"]), str(item["app"])))
    mem_items.sort(key=lambda item: (-item[0], item[1]))
    return (
        cpu_items[:TOP_APPS_LIMIT],
        [item for _, _, item in mem_items[:TOP_APPS_LIMIT]],
    )


def summarize_vm_range(session: Session, range_key: RangeKey) -> dict[str, Any]:
    """Summarize VM resource metrics and top apps across `range_key`."""
    slots = TimeSlots(range_key)
    rows = session.exec(
        select_samples(VmSample, slots.tier, slots.start, slots.end).where(
            VmSample.host_id == LOCAL_HOST_ID
        )
    ).all()
    if not rows:
        return {
            "scope": "vm",
            "range": range_key,
            "tier": slots.tier.value,
            "sample_count": 0,
            "summary": None,
            "top_apps_by_cpu": [],
            "top_apps_by_memory": [],
        }
    latest = rows[-1]
    disk_io = _avg_max(disk_io_bps(r.disk_read_bps, r.disk_write_bps) for r in rows)
    net_io = _avg_max(_net_total(r.net_rx_bps, r.net_tx_bps) for r in rows)
    top_cpu, top_mem = _top_apps_in_range(session, slots)
    return {
        "scope": "vm",
        "range": range_key,
        "tier": slots.tier.value,
        "sample_count": len(rows),
        "summary": {
            "cpu_percent": _stats_dict(
                summarize_series([(r.time, r.cpu_percent) for r in rows])
            ),
            "memory_percent": _stats_dict(
                summarize_series(
                    [(r.time, _pct(r.mem_used, r.mem_total)) for r in rows]
                )
            ),
            "memory_latest": f"{bytes_label(latest.mem_used)} / {bytes_label(latest.mem_total)}",
            "load_5": _stats_dict(
                summarize_series([(r.time, r.load_5) for r in rows], decimals=2)
            ),
            "disk_percent": _stats_dict(
                summarize_series(
                    [(r.time, _pct(r.disk_used, r.disk_total)) for r in rows]
                )
            ),
            "swap_percent": _stats_dict(
                summarize_series(
                    [
                        (r.time, _pct(r.swap_used, r.swap_total))
                        for r in rows
                        if r.swap_total > 0
                    ]
                )
            ),
            "disk_io_avg": rate_label(round(disk_io[0], 1)) if disk_io else "-",
            "disk_io_max": rate_label(round(disk_io[1], 1)) if disk_io else "-",
            "network_avg": rate_label(round(net_io[0], 1)) if net_io else "-",
            "network_max": rate_label(round(net_io[1], 1)) if net_io else "-",
        },
        "top_apps_by_cpu": top_cpu,
        "top_apps_by_memory": top_mem,
    }


def summarize_container_range(
    session: Session, container_id: int, name: str, range_key: RangeKey
) -> dict[str, Any]:
    """Summarize one container's resource metrics across `range_key`."""
    slots = TimeSlots(range_key)
    rows = session.exec(
        select_samples(ContainerSample, slots.tier, slots.start, slots.end).where(
            ContainerSample.container_id == container_id
        )
    ).all()
    if not rows:
        return {
            "scope": "container",
            "container": name,
            "range": range_key,
            "tier": slots.tier.value,
            "sample_count": 0,
            "summary": None,
        }
    latest = rows[-1]
    mem_vals = [r.mem_used for r in rows]
    disk_io = _avg_max(disk_io_bps(r.disk_read_bps, r.disk_write_bps) for r in rows)
    net_io = _avg_max(_net_total(r.net_rx_bps, r.net_tx_bps) for r in rows)
    return {
        "scope": "container",
        "container": name,
        "range": range_key,
        "tier": slots.tier.value,
        "sample_count": len(rows),
        "summary": {
            "cpu_percent": _stats_dict(
                summarize_series([(r.time, r.cpu_percent) for r in rows])
            ),
            "memory_min": bytes_label(min(mem_vals)),
            "memory_avg": bytes_label(round(sum(mem_vals) / len(mem_vals))),
            "memory_max": bytes_label(max(mem_vals)),
            "memory_latest": bytes_label(latest.mem_used),
            "memory_limit": bytes_label(latest.mem_limit)
            if latest.mem_limit > 0
            else "-",
            "disk_io_avg": rate_label(round(disk_io[0], 1)) if disk_io else "-",
            "disk_io_max": rate_label(round(disk_io[1], 1)) if disk_io else "-",
            "network_avg": rate_label(round(net_io[0], 1)) if net_io else "-",
            "network_max": rate_label(round(net_io[1], 1)) if net_io else "-",
        },
    }


def suggest_containers(
    query: str, live_names: Sequence[str], *, limit: int = 3
) -> list[str]:
    """Suggest up to `limit` live container names close to `query`."""
    needle = query.strip().lower()
    if not needle:
        return []
    substr = [name for name in sorted(live_names) if needle in name.lower()]
    if len(substr) >= limit:
        return substr[:limit]
    fuzzy = difflib.get_close_matches(needle, [n.lower() for n in live_names], n=limit)
    by_lower = {name.lower(): name for name in live_names}
    seen = set(substr)
    for match in fuzzy:
        original = by_lower[match]
        if original not in seen:
            substr.append(original)
            seen.add(original)
            if len(substr) >= limit:
                break
    return substr

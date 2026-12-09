"""Historical metric statistics and fuzzy container-name hints for MCP tools."""

import difflib
import math
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlmodel import Session, col, select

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
    valid = [(ts, val) for ts, val in points if val is not None]
    if not valid:
        return None
    values = [val for _, val in valid]
    ordered = sorted(values)
    p95_idx = min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)
    peak_ts, peak_val = max(valid, key=lambda pair: pair[1])
    return MetricStats(
        min=round(ordered[0], decimals),
        avg=round(sum(values) / len(values), decimals),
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


def _top_apps_in_range(
    session: Session, slots: TimeSlots
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Top apps by average CPU % and memory bytes over `slots` (enabled containers only)."""
    containers = session.exec(
        select(Container).where(
            Container.host_id == LOCAL_HOST_ID, col(Container.enabled).is_(True)
        )
    ).all()
    apps = {
        row.id: (row.compose_project or row.name)
        for row in containers
        if row.id is not None
    }
    if not apps:
        return [], []
    rows = session.exec(
        select_samples(ContainerSample, slots.tier, slots.start, slots.end).where(
            col(ContainerSample.container_id).in_(apps)
        )
    ).all()
    cpu_by_slot: dict[tuple[str, datetime], float] = {}
    mem_by_slot: dict[tuple[str, datetime], int] = {}
    for row in rows:
        app = apps[row.container_id]
        key = (app, row.time)
        if row.cpu_percent is not None:
            cpu_by_slot[key] = cpu_by_slot.get(key, 0.0) + row.cpu_percent
        mem_by_slot[key] = mem_by_slot.get(key, 0) + row.mem_used

    cpu_acc: dict[str, list[float]] = {}
    for (app, _), val in cpu_by_slot.items():
        cpu_acc.setdefault(app, []).append(val)
    mem_acc: dict[str, list[int]] = {}
    for (app, _), val in mem_by_slot.items():
        mem_acc.setdefault(app, []).append(val)

    top_cpu = sorted(
        (
            {
                "app": app,
                "avg_cpu_percent": round(sum(vals) / len(vals), 1),
                "max_cpu_percent": round(max(vals), 1),
            }
            for app, vals in cpu_acc.items()
        ),
        key=lambda item: (-float(item["avg_cpu_percent"]), str(item["app"])),
    )[:TOP_APPS_LIMIT]
    top_mem = sorted(
        (
            {
                "app": app,
                "avg_memory": bytes_label(round(sum(vals) / len(vals))),
                "max_memory": bytes_label(max(vals)),
                "_sort": sum(vals) / len(vals),
            }
            for app, vals in mem_acc.items()
        ),
        key=lambda item: (-float(item["_sort"]), str(item["app"])),
    )[:TOP_APPS_LIMIT]
    return top_cpu, [
        {k: v for k, v in item.items() if k != "_sort"} for item in top_mem
    ]


def summarize_vm_range(session: Session, range_key: RangeKey) -> dict[str, Any]:
    """Summarize VM resource metrics and top apps across `range_key`."""
    slots = TimeSlots(range_key)
    rows = list(
        session.exec(
            select_samples(VmSample, slots.tier, slots.start, slots.end).where(
                VmSample.host_id == LOCAL_HOST_ID
            )
        ).all()
    )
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
    disk_io = summarize_series(
        [(r.time, disk_io_bps(r.disk_read_bps, r.disk_write_bps)) for r in rows]
    )
    net_io = summarize_series(
        [(r.time, _net_total(r.net_rx_bps, r.net_tx_bps)) for r in rows]
    )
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
            "disk_io_avg": rate_label(disk_io.avg) if disk_io else "-",
            "disk_io_max": rate_label(disk_io.max) if disk_io else "-",
            "network_avg": rate_label(net_io.avg) if net_io else "-",
            "network_max": rate_label(net_io.max) if net_io else "-",
        },
        "top_apps_by_cpu": top_cpu,
        "top_apps_by_memory": top_mem,
    }


def summarize_container_range(
    session: Session, container_id: int, name: str, range_key: RangeKey
) -> dict[str, Any]:
    """Summarize one container's resource metrics across `range_key`."""
    slots = TimeSlots(range_key)
    rows = list(
        session.exec(
            select_samples(ContainerSample, slots.tier, slots.start, slots.end).where(
                ContainerSample.container_id == container_id
            )
        ).all()
    )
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
    disk_io = summarize_series(
        [(r.time, disk_io_bps(r.disk_read_bps, r.disk_write_bps)) for r in rows]
    )
    net_io = summarize_series(
        [(r.time, _net_total(r.net_rx_bps, r.net_tx_bps)) for r in rows]
    )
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
            "disk_io_avg": rate_label(disk_io.avg) if disk_io else "-",
            "disk_io_max": rate_label(disk_io.max) if disk_io else "-",
            "network_avg": rate_label(net_io.avg) if net_io else "-",
            "network_max": rate_label(net_io.max) if net_io else "-",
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

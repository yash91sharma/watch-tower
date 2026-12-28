"""Tests for GET /api/metrics/overview."""

from dataclasses import replace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from tests.factories import make_info
from wt.context import AppContext
from wt.metrics.calc import ContainerValues
from wt.metrics.vm import VmValues

pytestmark = pytest.mark.anyio

GIB = 1024**3


def values(cpu: float | None, mem: int, rx: float | None = 100.0) -> ContainerValues:
    return ContainerValues(
        cpu_percent=cpu,
        cpus=10,
        mem_used=mem,
        mem_limit=8 * GIB,
        net_rx_bps=rx,
        net_tx_bps=None,
        disk_read_bps=0.0,
        disk_write_bps=None,
    )


VM = VmValues(
    cpu_percent=25.0,
    cores=10,
    mem_used=2 * GIB,
    mem_total=8 * GIB,
    swap_used=0,
    swap_total=GIB,
    load_1=0.5,
    load_5=0.4,
    load_15=0.3,
    uptime_seconds=3700.0,
    disk_used=50 * GIB,
    disk_total=100 * GIB,
    disk_read_bps=1024.0,
    disk_write_bps=None,
)


@pytest.fixture
async def ctx(app: FastAPI) -> AppContext:
    context: AppContext = app.state.ctx
    for item in [
        make_info("web", project="site"),
        make_info("api", project="site"),
        make_info("db", project="data", state="exited"),
        make_info("tool"),
        make_info("cron"),
        make_info("secret", project="site", excluded=True),
    ]:
        await context.inventory.update(item)
    return context


async def get(client: httpx.AsyncClient) -> dict[str, Any]:
    response = await client.get("/api/metrics/overview")
    assert response.status_code == 200
    return response.json()


async def test_before_the_first_poll_there_are_no_values(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    body = await get(user_client)

    # Only the values that the UI shows.
    assert set(body) == {
        "vm",
        "counts",
        "groups",
        "ranges",
        "active_alerts",
        "breakdown",
        "traffic",
    }
    assert body["vm"] is None
    assert body["active_alerts"] == []
    assert body["traffic"] is None
    assert body["breakdown"] == {
        "cpu": [],
        "memory": [],
        "disk_io": [],
        "requests": [],
        "errors": [],
    }
    web = body["groups"][1]["containers"][1]
    assert web["name"] == "web"
    assert web["cpu_label"] == "-"


async def test_counts_and_groups_in_the_order_of_the_container_list(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    body = await get(user_client)

    # 2 projects, and 2 containers with no project: 4 apps. The excluded one is not counted.
    assert body["counts"] == {
        "apps_label": "4 apps",
        "containers_label": "4 running of 5 containers",
    }
    assert [g["label"] for g in body["groups"]] == ["data", "site", "Other"]
    assert [c["name"] for c in body["groups"][2]["containers"]] == ["cron", "tool"]
    assert [r["key"] for r in body["ranges"]] == ["1h", "6h", "24h", "7d", "30d"]
    assert body["ranges"][0]["label"] == "1 hour"


async def test_current_values_with_labels_and_group_sums(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    ctx.sampler.containers = {
        "web": values(cpu=9.09, mem=GIB),
        "api": values(cpu=None, mem=GIB // 2, rx=None),
        "tool": values(cpu=0.5, mem=1024),
    }
    ctx.sampler.vm = VM

    body = await get(user_client)

    site = body["groups"][1]
    assert site["cpu_label"] == "9.1% (0.91 core)"
    assert site["mem_label"] == "1.5 GiB"
    web = site["containers"][1]
    assert web == {
        "name": "web",
        "state": "running",
        "health": "none",
        "health_label": "no healthcheck",
        "cpu_label": "9.1% (0.91 core)",
        "mem_label": "1.0 / 8.0 GiB",
        "mem_used_label": "1.0 GiB",
        "network_label": "In 100 B/s, out -",
        "disk_io_label": "Read 0 B/s, write -",
    }
    # A stopped container has no values.
    db = body["groups"][0]
    assert db["cpu_label"] == "-"
    assert db["mem_label"] == "-"
    assert db["containers"][0]["mem_label"] == "-"
    assert db["containers"][0]["mem_used_label"] == "-"


async def test_the_health_of_the_containers_and_groups(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    await ctx.inventory.update(make_info("web", project="site", health="unhealthy"))
    await ctx.inventory.update(make_info("api", project="site", health="healthy"))
    # Docker keeps the last health of a stopped container. WT does not count it.
    await ctx.inventory.update(
        make_info("db", project="data", state="exited", health="unhealthy")
    )

    data, site, other = (await get(user_client))["groups"]

    assert [
        (c["name"], c["health"], c["health_label"]) for c in site["containers"]
    ] == [
        ("api", "healthy", "healthy"),
        ("web", "unhealthy", "unhealthy"),
    ]
    assert data["containers"][0]["health_label"] == "not running"
    assert [group["unhealthy_label"] for group in (data, site, other)] == [
        None,
        "1 unhealthy",
        None,
    ]
    assert [group["exited_label"] for group in (data, site, other)] == [
        "1 exited",
        None,
        None,
    ]


async def test_the_vm_values(user_client: httpx.AsyncClient, ctx: AppContext) -> None:
    ctx.sampler.containers = {
        "web": values(cpu=1.0, mem=GIB),
        "tool": values(cpu=1.0, mem=GIB),
    }
    ctx.sampler.vm = VM

    vm = (await get(user_client))["vm"]

    assert vm == {
        "cpu_percent": 25.0,
        "cpu_label": "25% (2.5 cores)",
        "mem_percent": 25.0,
        "mem_label": "2.0 / 8.0 GiB",
        "containers_mem_label": "2.0 GiB",
        "swap_percent": 0.0,
        "swap_label": "0 B / 1.0 GiB",
        "disk_percent": 50.0,
        "disk_label": "50.0 / 100.0 GiB",
        "disk_io_label": "Read 1.0 KiB/s, write -",
        "network_label": "In 200 B/s, out -",
        "load_label": "0.50 / 0.40 / 0.30",
        "uptime_label": "1 h 1 min",
    }


async def test_a_vm_with_no_swap(
    user_client: httpx.AsyncClient, ctx: AppContext
) -> None:
    ctx.sampler.vm = replace(VM, swap_total=0, cpu_percent=None)

    vm = (await get(user_client))["vm"]

    assert vm["swap_percent"] is None
    assert vm["swap_label"] == "0 / 0 B"
    assert vm["cpu_label"] == "-"


async def test_one_app_and_no_vm_values(
    user_client: httpx.AsyncClient, app: FastAPI
) -> None:
    context: AppContext = app.state.ctx
    await context.inventory.update(make_info("web", project="site"))
    # WT cannot read the VM: the cores come from the container.
    context.sampler.containers = {"web": values(cpu=20.0, mem=GIB)}

    body = await get(user_client)

    assert body["counts"]["apps_label"] == "1 app"
    assert body["vm"] is None
    assert body["groups"][0]["cpu_label"] == "20% (2.0 cores)"


async def test_sort_breakdown_and_active_alerts(
    user_client: httpx.AsyncClient, app: FastAPI
) -> None:
    from datetime import UTC, datetime

    from sqlmodel import Session

    from wt.db import LOCAL_HOST_ID
    from wt.db.models import AlertKind, AlertTrigger, ResourceAlert, Severity

    context: AppContext = app.state.ctx
    # 6 Compose apps + 1 standalone container to test Top-5 + Other + VM overhead.
    for i in range(6):
        await context.inventory.update(make_info(f"svc{i}", project=f"app{i}"))
    await context.inventory.update(make_info("solo"))
    await context.inventory.update(make_info("stopped", project="idle", state="exited"))

    context.sampler.vm = replace(
        VM,
        cpu_percent=80.0,
        mem_used=6 * GIB,
        disk_read_bps=5000.0,
        disk_write_bps=1000.0,
    )
    context.sampler.containers = {
        f"svc{i}": replace(
            values(cpu=float((i + 1) * 2), mem=(i + 1) * 100 * 1024 * 1024),
            disk_read_bps=float((i + 1) * 100),
            disk_write_bps=0.0,
        )
        for i in range(6)
    }
    context.sampler.containers["solo"] = ContainerValues(
        cpu_percent=None,
        cpus=10,
        mem_used=50 * 1024 * 1024,
        mem_limit=8 * GIB,
        net_rx_bps=None,
        net_tx_bps=None,
        disk_read_bps=None,
        disk_write_bps=None,
    )

    with Session(context.engine) as session:
        session.add(
            ResourceAlert(
                host_id=LOCAL_HOST_ID,
                alert_key="vm:cpu",
                kind=AlertKind.VM_CPU,
                severity=Severity.CRITICAL,
                trigger=AlertTrigger.THRESHOLD,
                container_name="svc5",
                app_label="app5",
                title="VM CPU high",
                message="svc5 uses high CPU.",
                detail="VM CPU 80%.",
                started_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        session.add(
            ResourceAlert(
                host_id=LOCAL_HOST_ID,
                alert_key="vm:disk",
                kind=AlertKind.VM_DISK,
                severity=Severity.NORMAL,
                trigger=AlertTrigger.THRESHOLD,
                container_name=None,
                app_label=None,
                title="VM disk space high",
                message="VM disk is 86% full.",
                detail="VM disk 86%.",
                started_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        session.commit()

    by_cpu = (await user_client.get("/api/metrics/overview?sort=cpu")).json()
    assert [g["label"] for g in by_cpu["groups"][:3]] == ["app5", "app4", "app3"]
    assert by_cpu["groups"][-1]["label"] == "idle"

    by_mem = (await user_client.get("/api/metrics/overview?sort=memory")).json()
    assert [g["label"] for g in by_mem["groups"][:2]] == ["app5", "app4"]

    assert [a["alert_key"] for a in by_cpu["active_alerts"]] == ["vm:cpu", "vm:disk"]
    assert by_cpu["active_alerts"][0]["path"] == "/containers/svc5"
    assert by_cpu["active_alerts"][1]["path"] is None

    cpu_slices = by_cpu["breakdown"]["cpu"]
    assert [s["kind"] for s in cpu_slices] == [
        "app",
        "app",
        "app",
        "app",
        "app",
        "other",
        "overhead",
    ]
    assert cpu_slices[0]["label"] == "app5"
    assert cpu_slices[0]["path"] == "/apps?group=app5"
    mem_slices = by_cpu["breakdown"]["memory"]
    assert any(s["kind"] == "other" for s in mem_slices)
    assert any(s["kind"] == "overhead" for s in mem_slices)
    io_slices = by_cpu["breakdown"]["disk_io"]
    assert any(s["kind"] == "overhead" for s in io_slices)


async def test_the_route_needs_a_session(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/metrics/overview")

    assert response.status_code == 401

"""Integration tests for the stateless Streamable HTTP /mcp endpoint and all 8 tools."""

import json
import logging
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlmodel import Session, select

from tests.factories import make_info
from tests.fake_docker import FakeDocker
from wt.auth.limit import WindowLimit
from wt.auth.mcp_tokens import create_mcp_token, delete_mcp_token
from wt.clock import FakeClock
from wt.context import AppContext
from wt.db import LOCAL_HOST_ID
from wt.db.models import (
    AlertKind,
    AlertTrigger,
    Container,
    ContainerSample,
    ErrorSource,
    ErrorType,
    ErrorTypeCount,
    Event,
    EventKind,
    LogSample,
    MetricTier,
    Notification,
    NotificationKind,
    NotificationPriority,
    RepoCache,
    ResourceAlert,
    Severity,
    SummaryStatus,
    Update,
    VmSample,
)
from wt.docker.logs import LogLine
from wt.metrics.calc import ContainerValues
from wt.metrics.vm import VmValues

pytestmark = pytest.mark.anyio


def _rpc(
    method: str, params: dict[str, Any] | None = None, req_id: int | None = 1
) -> dict[str, Any]:
    body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if req_id is not None:
        body["id"] = req_id
    if params is not None:
        body["params"] = params
    return body


async def _call_tool(
    client: httpx.AsyncClient,
    secret: str,
    name: str,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    resp = await client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {secret}"},
        json=_rpc("tools/call", {"name": name, "arguments": arguments or {}}),
    )
    assert resp.status_code == 200
    result: dict[str, Any] = resp.json()["result"]
    return result


@pytest.fixture
async def seeded(app: FastAPI, clock: FakeClock) -> tuple[AppContext, FakeDocker]:
    """Seed live containers, metrics, updates, alerts, notifications, and logs."""
    ctx: AppContext = app.state.ctx
    docker = FakeDocker()
    web = make_info(
        "web-app",
        "ghcr.io/org/web:1.0.0",
        docker_id="id-web",
        project="stack-a",
        health="healthy",
        source="https://github.com/org/web",
    )
    bad = make_info(
        "worker-1",
        "ghcr.io/org/worker:2.0.0",
        docker_id="id-worker",
        project="stack-b",
        state="running",
        health="unhealthy",
        source="https://github.com/org/worker",
    )
    stopped = make_info(
        "backup-job",
        "alpine:3.20",
        docker_id="id-backup",
        project=None,
        state="exited",
        health="none",
    )
    excluded = make_info(
        "secret-box",
        "vault:1.0",
        docker_id="id-secret",
        project="private",
        excluded=True,
    )
    for info in (web, bad, stopped, excluded):
        docker.add(info)
        await ctx.inventory.update(info)

    now = clock.now()
    docker.log_lines["web-app"] = [
        LogLine(
            now - timedelta(minutes=2),
            "stdout",
            "ready Authorization: Bearer topsecret123",
        ),
        LogLine(now - timedelta(minutes=1), "stderr", "timeout error api_key=leak999"),
    ]
    docker.log_lines["secret-box"] = [
        LogLine(now, "stdout", "should never be readable"),
    ]

    ctx.docker_state.connected = True
    ctx.sampler.vm = VmValues(
        cpu_percent=35.0,
        cores=4,
        mem_used=4_000_000_000,
        mem_total=8_000_000_000,
        swap_used=0,
        swap_total=0,
        load_1=0.8,
        load_5=0.9,
        load_15=0.7,
        disk_used=20_000_000_000,
        disk_total=100_000_000_000,
        disk_read_bps=1000.0,
        disk_write_bps=2000.0,
        uptime_seconds=3600.0,
    )
    ctx.sampler.containers = {
        "web-app": ContainerValues(
            cpu_percent=20.0,
            cpus=4,
            mem_used=1_000_000_000,
            mem_limit=8_000_000_000,
            net_rx_bps=500.0,
            net_tx_bps=1000.0,
            disk_read_bps=200.0,
            disk_write_bps=400.0,
        ),
        "worker-1": ContainerValues(
            cpu_percent=10.0,
            cpus=4,
            mem_used=500_000_000,
            mem_limit=2_000_000_000,
            net_rx_bps=100.0,
            net_tx_bps=200.0,
            disk_read_bps=0.0,
            disk_write_bps=0.0,
        ),
    }

    with Session(ctx.engine) as session:
        web_row = session.exec(
            select(Container).where(Container.name == "web-app")
        ).one()
        worker_row = session.exec(
            select(Container).where(Container.name == "worker-1")
        ).one()
        assert web_row.id is not None
        assert worker_row.id is not None

        session.add(
            RepoCache(
                repo="org/web",
                latest_tag="1.2.0",
                releases=[{"tag": "1.2.0", "notes": "Security patch"}],
                fetched_at=now,
            )
        )
        session.add(
            RepoCache(
                repo="org/worker",
                latest_tag="2.1.0",
                releases=[{"tag": "2.1.0", "notes": "Minor fix"}],
                fetched_at=now,
            )
        )
        session.add(
            Update(
                container_id=web_row.id,
                from_version="1.0.0",
                to_version="1.2.0",
                severity=Severity.CRITICAL,
                summary="Fixes auth bypass.",
                summary_status=SummaryStatus.OK,
                severity_reason="Security CVE fix",
                release_notes="A" * 4000,
            )
        )
        session.add(
            Update(
                container_id=worker_row.id,
                from_version="2.0.0",
                to_version="2.1.0",
                severity=Severity.NORMAL,
                summary="Small bug fix.",
                summary_status=SummaryStatus.OK,
                severity_reason="",
                release_notes="Minor release.",
            )
        )
        session.add(
            Event(
                container_id=worker_row.id,
                kind=EventKind.BECAME_UNHEALTHY,
                time=now - timedelta(hours=1),
            )
        )
        session.add(
            VmSample(
                host_id=LOCAL_HOST_ID,
                tier=MetricTier.MINUTE,
                time=now - timedelta(minutes=10),
                cpu_percent=35.0,
                mem_used=4_000_000_000,
                mem_total=8_000_000_000,
                swap_used=0,
                swap_total=0,
                load_1=0.8,
                load_5=0.9,
                load_15=0.7,
                disk_used=20_000_000_000,
                disk_total=100_000_000_000,
                disk_read_bps=1000.0,
                disk_write_bps=2000.0,
                net_rx_bps=600.0,
                net_tx_bps=1200.0,
            )
        )
        session.add(
            ContainerSample(
                container_id=web_row.id,
                tier=MetricTier.MINUTE,
                time=now - timedelta(minutes=10),
                cpu_percent=20.0,
                mem_used=1_000_000_000,
                mem_limit=8_000_000_000,
                net_rx_bps=500.0,
                net_tx_bps=1000.0,
                disk_read_bps=200.0,
                disk_write_bps=400.0,
            )
        )
        session.add(
            ResourceAlert(
                host_id=LOCAL_HOST_ID,
                alert_key="vm_cpu",
                kind=AlertKind.VM_CPU,
                severity=Severity.CRITICAL,
                trigger=AlertTrigger.THRESHOLD,
                container_name="web-app",
                app_label="stack-a",
                title="High VM CPU",
                message="VM CPU is 95% due to stack-a.",
                detail="VM CPU 95%",
                started_at=now - timedelta(minutes=15),
                resolved_at=None,
            )
        )
        session.add(
            ResourceAlert(
                host_id=LOCAL_HOST_ID,
                alert_key="vm_memory",
                kind=AlertKind.VM_MEMORY,
                severity=Severity.NORMAL,
                trigger=AlertTrigger.ANOMALY,
                container_name="worker-1",
                app_label="stack-b",
                title="High VM memory",
                message="Memory spiked.",
                detail="VM mem 88%",
                started_at=now - timedelta(hours=3),
                resolved_at=now - timedelta(hours=2),
            )
        )
        session.add(
            Notification(
                kind=NotificationKind.CUSTOM,
                priority=NotificationPriority.HIGH,
                title="Backup failed",
                body="restic exited with code 1",
                path="/",
                created_at=now - timedelta(minutes=5),
                read_at=None,
            )
        )
        session.add(
            Notification(
                kind=NotificationKind.UPDATE,
                priority=NotificationPriority.DEFAULT,
                title="Update found",
                body="web-app 1.2.0",
                path="/apps",
                created_at=now - timedelta(hours=1),
                read_at=now - timedelta(minutes=30),
            )
        )
        session.commit()

    new_ctx = replace(ctx, docker_factory=lambda: docker)
    app.state.ctx = new_ctx
    return new_ctx, docker


async def test_mcp_auth_headers_methods_and_transport_guards(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    # No tokens saved: rejects all methods with 401 and no-store header.
    resp = await client.post("/mcp", json=_rpc("ping"))
    assert resp.status_code == 401
    assert resp.headers["cache-control"] == "no-store, private"
    assert "Bearer" in resp.headers["www-authenticate"]
    assert (await client.get("/mcp")).status_code == 401
    assert (await client.delete("/mcp")).status_code == 401

    ctx: AppContext = app.state.ctx
    item, secret = create_mcp_token(ctx.engine, "Open WebUI")

    # Authenticated GET and DELETE return 405 Allow: POST.
    for method in ("GET", "DELETE"):
        r = await client.request(
            method, "/mcp", headers={"Authorization": f"Bearer {secret}"}
        )
        assert r.status_code == 405
        assert r.headers["allow"] == "POST"

    # Cross-origin browser request and Sec-Fetch-Site are blocked with 403.
    bad_origin = await client.post(
        "/mcp",
        headers={
            "Authorization": f"Bearer {secret}",
            "Origin": "https://evil.example",
        },
        json=_rpc("ping"),
    )
    assert bad_origin.status_code == 403

    bad_fetch = await client.post(
        "/mcp",
        headers={
            "Authorization": f"Bearer {secret}",
            "Sec-Fetch-Site": "cross-site",
        },
        json=_rpc("ping"),
    )
    assert bad_fetch.status_code == 403

    # Same-origin Origin header is allowed.
    same_origin = await client.post(
        "/mcp",
        headers={
            "Authorization": f"Bearer {secret}",
            "Origin": "https://wt",
        },
        json=_rpc("ping"),
    )
    assert same_origin.status_code == 200

    # Non-JSON Content-Type -> 415.
    bad_ct = await client.post(
        "/mcp",
        headers={
            "Authorization": f"Bearer {secret}",
            "Content-Type": "text/plain",
        },
        content="hello",
    )
    assert bad_ct.status_code == 415

    # Unsupported MCP-Protocol-Version header -> 400.
    bad_ver = await client.post(
        "/mcp",
        headers={
            "Authorization": f"Bearer {secret}",
            "MCP-Protocol-Version": "1999-01-01",
        },
        json=_rpc("ping"),
    )
    assert bad_ver.status_code == 400

    # Oversized body (> 64 KiB) -> 413.
    huge = await client.post(
        "/mcp",
        headers={
            "Authorization": f"Bearer {secret}",
            "Content-Type": "application/json",
        },
        content=b"{" + b" " * 70_000 + b"}",
    )
    assert huge.status_code == 413

    # Malformed JSON, or too deep for the parser -> 200 with JSON-RPC -32700 Parse error.
    for content in (b"{not-json", b"[" * 60_000):
        bad_json = await client.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {secret}",
                "Content-Type": "application/json",
            },
            content=content,
        )
        assert bad_json.status_code == 200
        assert bad_json.json()["error"]["code"] == -32700

    # Revoking token immediately rejects subsequent requests.
    assert delete_mcp_token(ctx.engine, item.id) is True
    assert (
        await client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {secret}"},
            json=_rpc("ping"),
        )
    ).status_code == 401


async def test_mcp_stateless_handshake_all_base_tools_and_audit_log(
    seeded: tuple[AppContext, FakeDocker],
    client: httpx.AsyncClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ctx, _ = seeded
    item, secret = create_mcp_token(ctx.engine, "Open WebUI", allow_logs=False)

    caplog.set_level(logging.INFO, logger="wt.mcp.router")

    # 1. Initialize + notification + ping (stateless Open WebUI flow).
    init = await client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {secret}"},
        json=_rpc("initialize", {"protocolVersion": "2025-11-25"}),
    )
    assert init.status_code == 200
    assert init.headers["mcp-protocol-version"] == "2025-11-25"
    assert init.json()["result"]["serverInfo"]["name"] == "watch-tower"

    notif = await client.post(
        "/mcp",
        headers={
            "Authorization": f"Bearer {secret}",
            "MCP-Protocol-Version": "2025-11-25",
        },
        json=_rpc("notifications/initialized", req_id=None),
    )
    assert notif.status_code == 202
    assert notif.content == b""

    # 2. tools/list hides get_container_logs when allow_logs=False.
    listed = await client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {secret}"},
        json=_rpc("tools/list"),
    )
    names = [t["name"] for t in listed.json()["result"]["tools"]]
    assert names == [
        "get_homelab_overview",
        "list_containers",
        "get_container_detail",
        "get_metrics_summary",
        "list_updates",
        "list_alerts",
        "list_notifications",
        "get_traffic_summary",
    ]

    # 3. get_homelab_overview
    overview = await _call_tool(client, secret, "get_homelab_overview")
    assert overview["isError"] is False
    ov = overview["structuredContent"]
    assert ov["docker_connected"] is True
    assert ov["counts"]["containers_total"] == 3
    assert ov["counts"]["containers_running"] == 2
    assert ov["counts"]["critical_updates"] == 1
    assert ov["counts"]["active_alerts"] == 1
    assert ov["counts"]["unread_notifications"] == 1
    assert ov["problems"]["unhealthy_containers"] == ["worker-1"]
    assert ov["problems"]["stopped_containers"] == ["backup-job"]
    assert "secret-box" not in json.dumps(ov)

    # 4. list_containers with filters
    all_c = await _call_tool(client, secret, "list_containers")
    assert [c["name"] for c in all_c["structuredContent"]["containers"]] == [
        "web-app",
        "worker-1",
        "backup-job",
    ]
    unhealthy = await _call_tool(
        client, secret, "list_containers", {"health": "unhealthy"}
    )
    assert [c["name"] for c in unhealthy["structuredContent"]["containers"]] == [
        "worker-1"
    ]
    stopped = await _call_tool(client, secret, "list_containers", {"state": "stopped"})
    assert [c["name"] for c in stopped["structuredContent"]["containers"]] == [
        "backup-job"
    ]
    running_only = await _call_tool(
        client, secret, "list_containers", {"state": "running"}
    )
    assert [c["name"] for c in running_only["structuredContent"]["containers"]] == [
        "web-app",
        "worker-1",
    ]
    by_proj = await _call_tool(
        client,
        secret,
        "list_containers",
        {"project": "stack-a", "state": "running", "has_update": True},
    )
    assert [c["name"] for c in by_proj["structuredContent"]["containers"]] == [
        "web-app"
    ]
    # An empty project is no filter.
    no_project = await _call_tool(client, secret, "list_containers", {"project": ""})
    assert no_project["structuredContent"] == all_c["structuredContent"]

    no_upd = await _call_tool(client, secret, "list_containers", {"has_update": False})
    assert [c["name"] for c in no_upd["structuredContent"]["containers"]] == [
        "backup-job"
    ]

    # 5. get_container_detail (default, with release notes, typo, excluded)
    detail = await _call_tool(
        client, secret, "get_container_detail", {"name": "web-app"}
    )
    assert detail["isError"] is False
    assert detail["structuredContent"]["update"]["severity"] == "critical"
    assert "release_notes" not in detail["structuredContent"]["update"]

    detail_notes = await _call_tool(
        client,
        secret,
        "get_container_detail",
        {"name": "web-app", "include_release_notes": True},
    )
    notes_text = detail_notes["structuredContent"]["update"]["release_notes"]
    assert notes_text.endswith("...")
    assert len(notes_text) <= 3003

    worker_detail = await _call_tool(
        client,
        secret,
        "get_container_detail",
        {"name": "worker-1", "include_release_notes": True},
    )
    assert len(worker_detail["structuredContent"]["events"]) == 1
    assert (
        worker_detail["structuredContent"]["update"]["release_notes"]
        == "Minor release."
    )

    backup_detail = await _call_tool(
        client, secret, "get_container_detail", {"name": "backup-job"}
    )
    assert backup_detail["structuredContent"]["update"] is None

    typo = await _call_tool(client, secret, "get_container_detail", {"name": "web-ap"})
    assert typo["isError"] is True
    assert "web-app" in typo["content"][0]["text"]

    excluded = await _call_tool(
        client, secret, "get_container_detail", {"name": "secret-box"}
    )
    assert excluded["isError"] is True
    assert (
        "secret-box" not in json.dumps(excluded)
        or "not found" in excluded["content"][0]["text"].lower()
    )

    # 6. get_metrics_summary (VM, container, missing container)
    vm_stats = await _call_tool(client, secret, "get_metrics_summary", {"range": "1h"})
    assert vm_stats["isError"] is False
    assert vm_stats["structuredContent"]["sample_count"] == 1

    c_stats = await _call_tool(
        client,
        secret,
        "get_metrics_summary",
        {"range": "1h", "container": "web-app"},
    )
    assert c_stats["isError"] is False
    assert c_stats["structuredContent"]["container"] == "web-app"

    bad_c_stats = await _call_tool(
        client,
        secret,
        "get_metrics_summary",
        {"range": "1h", "container": "nope"},
    )
    assert bad_c_stats["isError"] is True

    # 7. list_updates
    all_updates = await _call_tool(client, secret, "list_updates")
    assert len(all_updates["structuredContent"]["updates"]) == 2
    crit_updates = await _call_tool(
        client, secret, "list_updates", {"severity": "critical"}
    )
    assert [u["container"] for u in crit_updates["structuredContent"]["updates"]] == [
        "web-app"
    ]

    # 8. list_alerts
    active_a = await _call_tool(client, secret, "list_alerts", {"status": "active"})
    assert len(active_a["structuredContent"]["alerts"]) == 1
    resolved_a = await _call_tool(client, secret, "list_alerts", {"status": "resolved"})
    assert len(resolved_a["structuredContent"]["alerts"]) == 1
    all_a = await _call_tool(client, secret, "list_alerts", {"status": "all"})
    assert len(all_a["structuredContent"]["alerts"]) == 2

    # 9. list_notifications
    unread_n = await _call_tool(
        client, secret, "list_notifications", {"unread_only": True}
    )
    assert unread_n["structuredContent"]["unread_count"] == 1
    assert len(unread_n["structuredContent"]["notifications"]) == 1
    custom_n = await _call_tool(
        client, secret, "list_notifications", {"kind": "custom"}
    )
    assert [n["title"] for n in custom_n["structuredContent"]["notifications"]] == [
        "Backup failed"
    ]

    # Audit log includes token_prefix and never leaks plaintext secret.
    assert item.token_prefix in caplog.text
    assert secret not in caplog.text


async def test_mcp_logs_guardrails_concurrency_and_docker_errors(
    seeded: tuple[AppContext, FakeDocker],
    client: httpx.AsyncClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ctx, docker = seeded
    _, no_logs_secret = create_mcp_token(ctx.engine, "Cloud", allow_logs=False)
    _, logs_secret = create_mcp_token(ctx.engine, "Local", allow_logs=True)

    denied = await _call_tool(
        client, no_logs_secret, "get_container_logs", {"name": "web-app"}
    )
    assert denied["isError"] is True

    listed = await client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {logs_secret}"},
        json=_rpc("tools/list"),
    )
    assert "get_container_logs" in [t["name"] for t in listed.json()["result"]["tools"]]

    caplog.set_level(logging.INFO, logger="wt.mcp.router")
    logs = await _call_tool(
        client,
        logs_secret,
        "get_container_logs",
        {
            "name": "web-app",
            "lines": 50,
            "since_minutes": 10,
            "stream": "stderr",
            "filter": "timeout",
        },
    )
    assert logs["isError"] is False
    data = logs["structuredContent"]
    assert data["untrusted_data"] is True
    assert data["returned_lines"] == 1
    # WT sends the text as it is in the log.
    assert [line["text"] for line in data["lines"]] == ["timeout error api_key=leak999"]
    assert "redacted_count" not in data
    assert "topsecret123" not in caplog.text
    assert "leak999" not in caplog.text

    # Bounded fetch stops at MAX_FETCH_LINES.
    docker.log_lines["web-app"] = [
        LogLine(None, "stdout", f"line-{i}") for i in range(1050)
    ]
    bounded = await _call_tool(
        client,
        logs_secret,
        "get_container_logs",
        {"name": "web-app", "lines": 10, "filter": "line"},
    )
    assert bounded["isError"] is False
    assert bounded["structuredContent"]["returned_lines"] == 10
    assert bounded["structuredContent"]["truncated"] is True

    # Excluded container is blocked.
    hidden = await _call_tool(
        client, logs_secret, "get_container_logs", {"name": "secret-box"}
    )
    assert hidden["isError"] is True

    # Concurrency cap returns tool error cleanly.
    sentinels = [object() for _ in range(4)]
    ctx.active_mcp_log_reads.update(sentinels)
    try:
        busy = await _call_tool(
            client, logs_secret, "get_container_logs", {"name": "web-app"}
        )
        assert busy["isError"] is True
        assert "Too many" in busy["content"][0]["text"]
    finally:
        ctx.active_mcp_log_reads.difference_update(sentinels)

    # Docker failure returns clean tool error.
    docker.fail = True
    failed = await _call_tool(
        client, logs_secret, "get_container_logs", {"name": "web-app"}
    )
    assert failed["isError"] is True


async def test_wrong_mcp_tokens_do_not_block_a_correct_token(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    _, secret = create_mcp_token(ctx.engine, "Client")

    for _ in range(5):
        r = await client.post(
            "/mcp",
            headers={"Authorization": "Bearer wtm_wrong"},
            json=_rpc("ping"),
        )
        assert r.status_code == 401

    blocked = await client.post(
        "/mcp",
        headers={"Authorization": "Bearer wtm_wrong"},
        json=_rpc("ping"),
    )
    assert blocked.status_code == 429
    assert "retry-after" in blocked.headers
    assert ctx.login_limit.retry_after() is None

    # Nobody can guess an MCP token, so the correct one always works.
    correct = await client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {secret}"},
        json=_rpc("ping"),
    )
    assert correct.status_code == 200

    # Test call-rate WindowLimit independently.
    app.state.ctx = replace(
        ctx, mcp_call_limit=WindowLimit(max_calls=1, window=timedelta(minutes=1))
    )
    assert (
        await client.post(
            "/mcp",
            headers={"Authorization": f"Bearer {secret}"},
            json=_rpc("ping"),
        )
    ).status_code == 200
    throttled = await client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {secret}"},
        json=_rpc("ping"),
    )
    assert throttled.status_code == 429
    assert "retry-after" in throttled.headers


async def test_mcp_path_never_serves_spa_index(tmp_path: Any) -> None:
    from wt.config import Env
    from wt.main import create_app

    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html>SPA</html>")
    app = create_app(Env(data_dir=tmp_path / "data"), workers=[], static_dir=static_dir)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="https://wt"
        ) as http:
            resp = await http.get("/mcp")
            assert resp.status_code == 401
            assert "<html>" not in resp.text


def _add_traffic(ctx: AppContext, now: Any) -> None:
    with Session(ctx.engine) as session:
        web = session.exec(select(Container).where(Container.name == "web-app")).one()
        assert web.id is not None
        minute = now.replace(second=0, microsecond=0)
        for back in (1, 2):
            session.add(
                LogSample(
                    container_id=web.id,
                    tier=MetricTier.MINUTE,
                    time=minute - timedelta(minutes=back),
                    requests=50,
                    status_2xx=48,
                    status_5xx=2,
                    errors=3,
                    failed_logins=1,
                    durations=[0, 50, 0, 0, 0, 0, 0],
                )
            )
        error = ErrorType(
            container_id=web.id,
            source=ErrorSource.LOG,
            key="k1",
            text="db timeout after <*> ms",
            first_seen=minute - timedelta(minutes=2),
            last_seen=minute - timedelta(minutes=1),
        )
        session.add(error)
        session.flush()
        assert error.id is not None
        session.add(
            ErrorTypeCount(
                error_type_id=error.id, time=minute.replace(minute=0), count=6
            )
        )
        session.add(
            ResourceAlert(
                host_id=LOCAL_HOST_ID,
                alert_key="container:errors:web-app",
                kind=AlertKind.CONTAINER_ERRORS,
                severity=Severity.NORMAL,
                trigger=AlertTrigger.THRESHOLD,
                container_name="web-app",
                title="web-app: server errors",
                message="m",
                detail="d",
                started_at=now,
            )
        )
        session.commit()


async def test_mcp_traffic_summary_and_error_types(
    seeded: tuple[AppContext, FakeDocker], client: httpx.AsyncClient, clock: FakeClock
) -> None:
    ctx, _ = seeded
    _add_traffic(ctx, clock.now())
    _, no_logs_secret = create_mcp_token(ctx.engine, "Cloud", allow_logs=False)
    _, logs_secret = create_mcp_token(ctx.engine, "Local", allow_logs=True)

    summary = await _call_tool(
        client, no_logs_secret, "get_traffic_summary", {"range": "1h"}
    )

    assert summary["isError"] is False
    assert summary["structuredContent"] == {
        "range": "1h",
        "access_log": "No access log found. See the README.",
        "containers": [
            {
                "name": "web-app",
                "requests": 100,
                "server_errors": 4,
                "server_error_percent": 4.0,
                "p95": "243 ms",
                "error_lines": 6,
                "failed_logins": 2,
                "open_alerts": ["web-app: server errors"],
            }
        ],
    }

    denied = await _call_tool(
        client, no_logs_secret, "list_error_types", {"name": "web-app"}
    )
    assert denied["isError"] is True

    types = await _call_tool(
        client, logs_secret, "list_error_types", {"name": "web-app"}
    )

    content = types["structuredContent"]
    assert (content["container"], content["range"], content["untrusted_data"]) == (
        "web-app",
        "24h",
        True,
    )
    assert content["error_types"] == [
        {
            "text": "db timeout after <*> ms",
            "source": "log",
            "count": 6,
            "first_seen": content["error_types"][0]["first_seen"],
            "last_seen": content["error_types"][0]["last_seen"],
            "new": False,
        }
    ]
    hidden = await _call_tool(
        client, logs_secret, "list_error_types", {"name": "secret-box"}
    )
    assert hidden["isError"] is True

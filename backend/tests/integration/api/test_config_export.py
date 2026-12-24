"""Tests for GET /api/config/export."""

from dataclasses import replace

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlmodel import Session

from tests.factories import make_info
from wt.clock import FakeClock
from wt.config import Settings, save_settings
from wt.context import AppContext
from wt.db import LOCAL_HOST_ID
from wt.db.models import Container


def add_data(ctx: AppContext) -> None:
    save_settings(
        ctx.engine,
        Settings(
            check_interval_hours=6,
            llm_model="qwen3:4b",
            metrics_interval_seconds=30,
        ),
    )
    with Session(ctx.engine) as session:
        session.add(
            Container(
                host_id=LOCAL_HOST_ID,
                name="web",
                docker_id="abc",
                image="nginx",
                tag="1.27",
                release_source="nginx/nginx",
                source_confirmed=True,
                uptime_url="http://web:8080/health",
                crash_wait_minutes=10,
                alert_errors=False,
                alert_p95_ms=800,
            )
        )
        session.add(
            Container(host_id=LOCAL_HOST_ID, name="db", image="postgres", tag="16")
        )
        session.commit()


@pytest.mark.anyio
async def test_export_has_settings_and_container_values(
    app: FastAPI, user_client: httpx.AsyncClient, clock: FakeClock
) -> None:
    add_data(app.state.ctx)
    # "db" has no admin values. It is in the file because Docker has it now.
    await app.state.ctx.inventory.update(make_info("db", "postgres:16"))

    response = await user_client.get("/api/config/export")

    assert response.status_code == 200
    assert response.headers["content-disposition"] == (
        'attachment; filename="wt-config-2026-01-01.json"'
    )
    body = response.json()
    assert body["format_version"] == 1
    assert (
        body["settings"]
        == Settings(
            check_interval_hours=6,
            llm_model="qwen3:4b",
            metrics_interval_seconds=30,
        ).model_dump()
    )
    no_health = {
        "uptime_url": None,
        "uptime_interval_minutes": None,
        "uptime_failures": None,
        "crash_alert": None,
        "crash_wait_minutes": None,
        "alert_errors": None,
        "alert_slow": None,
        "alert_log_errors": None,
        "alert_auth": None,
        "alert_error_percent": None,
        "alert_min_requests": None,
        "alert_p95_ms": None,
        "alert_error_lines": None,
        "alert_failed_logins": None,
    }
    assert body["containers"] == [
        {
            "name": "db",
            "release_source": "dockerhub:library/postgres",
            "source_confirmed": False,
            **no_health,
        },
        {
            "name": "web",
            "release_source": "nginx/nginx",
            "source_confirmed": True,
            **no_health,
            "uptime_url": "http://web:8080/health",
            "crash_wait_minutes": 10,
            "alert_errors": False,
            "alert_p95_ms": 800,
        },
    ]


@pytest.mark.anyio
async def test_export_has_no_secret(
    app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    env = ctx.env.model_copy(
        update={
            "github_token": SecretStr("s3cret-github"),
            "push_token": SecretStr("s3cret-push"),
            "llm_api_key": SecretStr("s3cret-llm"),
        }
    )
    app.state.ctx = replace(ctx, env=env)
    add_data(ctx)

    response = await user_client.get("/api/config/export")

    assert response.status_code == 200
    assert "s3cret" not in response.text
    assert "token" not in response.text
    assert "api_key" not in response.text


@pytest.mark.anyio
async def test_export_skips_a_gone_container_with_no_admin_values(
    app: FastAPI, user_client: httpx.AsyncClient, clock: FakeClock
) -> None:
    ctx: AppContext = app.state.ctx
    with Session(ctx.engine) as session:
        # Gone (for example a "docker run --rm" container): WT detects its values again.
        session.add(Container(host_id=LOCAL_HOST_ID, name="once", release_source="a/b"))
        # Gone, but with admin values: they stay in the file.
        session.add(Container(host_id=LOCAL_HOST_ID, name="src", source_confirmed=True))
        session.add(Container(host_id=LOCAL_HOST_ID, name="alert", crash_alert=False))
        session.add(Container(host_id=LOCAL_HOST_ID, name="slow", alert_p95_ms=900))
        session.commit()

    body = (await user_client.get("/api/config/export")).json()

    assert [item["name"] for item in body["containers"]] == ["alert", "slow", "src"]

"""Tests for POST /api/config/import."""

import asyncio
from dataclasses import replace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlmodel import Session, select

from wt.bus import Topic
from wt.config import Settings, load_settings
from wt.context import AppContext
from wt.db import LOCAL_HOST_ID
from wt.db.models import Container, Setting

NO_HEALTH: dict[str, Any] = {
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
WEB_HEALTH: dict[str, Any] = {
    **NO_HEALTH,
    "uptime_url": "http://web:8080/health?full=1",
    "uptime_interval_minutes": 30,
    "uptime_failures": 2,
    "crash_alert": False,
    "crash_wait_minutes": 10,
    "alert_auth": False,
    "alert_error_percent": 2.5,
    "alert_failed_logins": 30,
}
CONFIG: dict[str, Any] = {
    "format_version": 1,
    "settings": Settings(
        check_interval_hours=12, llm_model="qwen3:4b", metrics_interval_seconds=5
    ).model_dump(),
    "containers": [
        {"name": "db", "release_source": None, "source_confirmed": True, **NO_HEALTH},
        {
            "name": "web",
            "release_source": "nginx/nginx",
            "source_confirmed": True,
            **WEB_HEALTH,
        },
    ],
}


def add_container(ctx: AppContext, name: str) -> None:
    with Session(ctx.engine) as session:
        session.add(
            Container(host_id=LOCAL_HOST_ID, name=name, docker_id="id1", image="x")
        )
        session.commit()


def db_state(
    ctx: AppContext,
) -> tuple[list[tuple[str, Any]], list[tuple[str, str | None, bool]]]:
    with Session(ctx.engine) as session:
        settings = [(row.key, row.value) for row in session.exec(select(Setting))]
        containers = [
            (row.name, row.release_source, row.source_confirmed)
            for row in session.exec(select(Container))
        ]
    return sorted(settings), sorted(containers)


async def do_import(
    client: httpx.AsyncClient, body: Any, dry_run: bool
) -> httpx.Response:
    return await client.post(
        f"/api/config/import?dry_run={str(dry_run).lower()}", json=body
    )


@pytest.mark.anyio
async def test_import_of_an_export_into_an_empty_db_gives_the_same_export(
    app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    response = await do_import(user_client, CONFIG, dry_run=False)

    assert response.status_code == 200
    assert response.json() == {
        "dry_run": False,
        "valid": True,
        "settings": 12,
        "containers_added": 2,
        "containers_updated": 0,
        "errors": [],
    }
    export = (await user_client.get("/api/config/export")).json()
    assert export == CONFIG


@pytest.mark.anyio
async def test_import_keeps_a_docker_hub_source(
    app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    source = {
        "name": "search",
        "release_source": "dockerhub:searxng/searxng",
        "source_confirmed": True,
    }
    body = {**CONFIG, "containers": [source]}

    response = await do_import(user_client, body, dry_run=False)

    assert response.json()["valid"] is True
    export = (await user_client.get("/api/config/export")).json()
    assert export["containers"] == [{**source, **NO_HEALTH}]


@pytest.mark.anyio
async def test_import_updates_known_containers_by_name(
    app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    add_container(ctx, "web")

    response = await do_import(user_client, CONFIG, dry_run=False)

    assert response.json()["containers_added"] == 1
    assert response.json()["containers_updated"] == 1
    with Session(ctx.engine) as session:
        web = session.exec(select(Container).where(Container.name == "web")).one()
    assert (web.docker_id, web.release_source, web.source_confirmed) == (
        "id1",
        "nginx/nginx",
        True,
    )


@pytest.mark.anyio
async def test_dry_run_gives_counts_and_changes_nothing(
    app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    add_container(ctx, "web")
    before = db_state(ctx)

    response = await do_import(user_client, CONFIG, dry_run=True)

    assert response.status_code == 200
    assert response.json() == {
        "dry_run": True,
        "valid": True,
        "settings": 12,
        "containers_added": 1,
        "containers_updated": 1,
        "errors": [],
    }
    assert db_state(ctx) == before


BAD_FILES: list[Any] = [
    {**CONFIG, "format_version": 2},
    {**CONFIG, "unknown_key": True},
    {**CONFIG, "settings": {**CONFIG["settings"], "check_interval_hours": 0}},
    {
        **CONFIG,
        "containers": [
            {"name": "web", "release_source": "https://x", "source_confirmed": True}
        ],
    },
    {
        **CONFIG,
        "containers": [
            {
                "name": "web",
                "release_source": None,
                "source_confirmed": True,
                "extra": 1,
            }
        ],
    },
    {**CONFIG, "containers": [CONFIG["containers"][0], CONFIG["containers"][0]]},
    {
        **CONFIG,
        "containers": [
            {"name": f"c-{i}", "release_source": None, "source_confirmed": False}
            for i in range(1001)
        ],
    },
    [1, 2, 3],
]


@pytest.mark.anyio
@pytest.mark.parametrize("bad", BAD_FILES)
async def test_dry_run_of_a_bad_file_gives_errors(
    user_client: httpx.AsyncClient, bad: Any
) -> None:
    response = await do_import(user_client, bad, dry_run=True)

    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is False
    assert body["errors"]
    assert all(set(item) == {"field", "message"} for item in body["errors"])


@pytest.mark.anyio
@pytest.mark.parametrize("bad", BAD_FILES)
async def test_a_bad_file_changes_nothing(
    app: FastAPI, user_client: httpx.AsyncClient, bad: Any
) -> None:
    ctx: AppContext = app.state.ctx
    add_container(ctx, "web")
    before = db_state(ctx)

    response = await do_import(user_client, bad, dry_run=False)

    assert response.status_code == 422
    assert db_state(ctx) == before
    assert load_settings(ctx.engine) == Settings()


@pytest.mark.anyio
async def test_real_import_publishes_settings(
    app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    with ctx.bus.subscribe([Topic.SETTINGS]) as subscription:
        await do_import(user_client, CONFIG, dry_run=True)
        assert subscription.empty()

        await do_import(user_client, CONFIG, dry_run=False)

        message = await asyncio.wait_for(subscription.get(), timeout=1)
    assert message.topic is Topic.SETTINGS


@pytest.mark.anyio
async def test_import_rejects_blocked_llm_url(
    user_client: httpx.AsyncClient,
) -> None:
    bad = {
        **CONFIG,
        "settings": {**CONFIG["settings"], "llm_url": "http://127.0.0.1:11434"},
    }

    dry = await do_import(user_client, bad, dry_run=True)
    real = await do_import(user_client, bad, dry_run=False)

    assert dry.status_code == 200
    assert dry.json()["valid"] is False
    assert dry.json()["errors"][0]["field"] == "settings.llm_url"
    assert real.status_code == 422
    assert real.json()["detail"][0]["field"] == "settings.llm_url"


@pytest.mark.anyio
async def test_import_requires_https_llm_url_when_api_key_is_set(
    app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    env = ctx.env.model_copy(update={"llm_api_key": SecretStr("s3cret-llm")})
    app.state.ctx = replace(ctx, env=env)
    bad = {
        **CONFIG,
        "settings": {**CONFIG["settings"], "llm_url": "http://llm.example.com:11434"},
    }

    dry = await do_import(user_client, bad, dry_run=True)
    real = await do_import(user_client, bad, dry_run=False)

    assert dry.status_code == 200
    assert dry.json()["valid"] is False
    assert dry.json()["errors"][0]["field"] == "settings.llm_url"
    assert "https://" in dry.json()["errors"][0]["message"]
    assert real.status_code == 422


@pytest.mark.anyio
async def test_import_accepts_old_export_without_alert_preset(
    app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    old_settings = {k: v for k, v in CONFIG["settings"].items() if k != "alert_preset"}
    old_config = {**CONFIG, "settings": old_settings}

    response = await do_import(user_client, old_config, dry_run=False)

    assert response.status_code == 200
    assert load_settings(app.state.ctx.engine).alert_preset == "medium"


@pytest.mark.anyio
async def test_import_accepts_old_containers_without_health_fields(
    app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    old_config = {
        **CONFIG,
        "containers": [
            {"name": "web", "release_source": "nginx/nginx", "source_confirmed": True}
        ],
    }

    response = await do_import(user_client, old_config, dry_run=False)

    assert response.status_code == 200
    with Session(app.state.ctx.engine) as session:
        row = session.exec(select(Container).where(Container.name == "web")).one()
    assert (row.uptime_url, row.crash_alert) == (None, None)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("ftp://web/health", "Give an http or https URL"),
        ("http://127.0.0.1:8080/health", "This host is not allowed"),
    ],
)
async def test_import_rejects_a_bad_uptime_url(
    user_client: httpx.AsyncClient, url: str, message: str
) -> None:
    bad = {
        **CONFIG,
        "containers": [
            CONFIG["containers"][0],
            {**CONFIG["containers"][1], "uptime_url": url},
        ],
    }

    dry = await do_import(user_client, bad, dry_run=True)
    real = await do_import(user_client, bad, dry_run=False)

    assert dry.status_code == 200
    assert dry.json()["valid"] is False
    assert dry.json()["errors"][0]["field"] == "containers.1.uptime_url"
    assert message in dry.json()["errors"][0]["message"]
    assert real.status_code == 422
    assert real.json()["detail"][0]["field"] == "containers.1.uptime_url"


@pytest.mark.anyio
async def test_import_of_an_old_file_lowers_a_p95_limit_that_wt_cannot_measure(
    app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    web = {**CONFIG["containers"][1], "alert_p95_ms": 8000}

    response = await do_import(
        user_client, {**CONFIG, "containers": [web]}, dry_run=False
    )

    assert response.json()["valid"] is True
    export = (await user_client.get("/api/config/export")).json()
    assert export["containers"] == [{**web, "alert_p95_ms": 5000}]

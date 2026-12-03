"""Tests for GET and PUT /api/settings."""

import asyncio
from dataclasses import replace

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from wt.bus import Topic
from wt.context import AppContext

NEW_VALUES = {
    "check_interval_hours": 6,
    "restart_count": 4,
    "restart_window_minutes": 20,
    "llm_url": "http://llm.example.com:11434",
    "llm_model": "qwen3:4b",
    "metrics_interval_seconds": 30,
}


@pytest.mark.anyio
async def test_get_gives_defaults_and_secret_state(
    user_client: httpx.AsyncClient,
) -> None:
    response = await user_client.get("/api/settings")

    assert response.status_code == 200
    body = response.json()
    assert body["values"] == {
        "check_interval_hours": 24,
        "restart_count": 3,
        "restart_window_minutes": 10,
        "llm_url": None,
        "llm_model": None,
        "metrics_interval_seconds": 10,
    }
    # The UI shows these values in the metrics interval select.
    assert body["metrics_intervals"] == [5, 10, 15, 30, 60]
    assert body["secrets"] == {
        "github_token": "not set",
        "push_token": "not set",
        "llm_api_key": "not set",
        "secret_key": "not set",
    }


@pytest.mark.anyio
async def test_no_secret_value_in_a_response(
    app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    env = ctx.env.model_copy(
        update={
            "github_token": SecretStr("s3cret-github"),
            "push_token": SecretStr("s3cret-push"),
            "llm_api_key": SecretStr("s3cret-llm"),
            "secret_key": SecretStr("s3cret-key-that-is-32-chars-long!"),
        }
    )
    app.state.ctx = replace(ctx, env=env)

    get = await user_client.get("/api/settings")
    put = await user_client.put(
        "/api/settings",
        json={**NEW_VALUES, "llm_url": "https://llm.example.com:11434"},
    )

    for response in (get, put):
        assert "s3cret" not in response.text
        assert response.json()["secrets"] == {
            "github_token": "set",
            "push_token": "set",
            "llm_api_key": "set",
            "secret_key": "set",
        }


@pytest.mark.anyio
async def test_put_saves_the_values(user_client: httpx.AsyncClient) -> None:
    response = await user_client.put("/api/settings", json=NEW_VALUES)

    assert response.status_code == 200
    assert response.json()["values"] == NEW_VALUES
    assert (await user_client.get("/api/settings")).json()["values"] == NEW_VALUES


@pytest.mark.anyio
async def test_a_save_publishes_settings(
    app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    with ctx.bus.subscribe([Topic.SETTINGS]) as subscription:
        await user_client.put("/api/settings", json=NEW_VALUES)

        message = await asyncio.wait_for(subscription.get(), timeout=1)

    assert message.topic is Topic.SETTINGS


@pytest.mark.anyio
async def test_bad_values_give_one_error_per_field(
    user_client: httpx.AsyncClient,
) -> None:
    bad = {**NEW_VALUES, "check_interval_hours": 0, "llm_url": "ftp://x"}

    response = await user_client.put("/api/settings", json=bad)

    assert response.status_code == 422
    fields = sorted(item["field"] for item in response.json()["detail"])
    assert fields == ["check_interval_hours", "llm_url"]
    assert (await user_client.get("/api/settings")).json()["values"][
        "check_interval_hours"
    ] == 24


@pytest.mark.anyio
@pytest.mark.parametrize(
    "blocked_url",
    [
        "http://127.0.0.1:11434",
        "http://localhost:11434",
        "http://169.254.169.254",
        "http://wt-socket-proxy:2375",
    ],
)
async def test_put_rejects_blocked_llm_url(
    app: FastAPI, user_client: httpx.AsyncClient, blocked_url: str
) -> None:
    ctx: AppContext = app.state.ctx
    env = ctx.env.model_copy(update={"docker_host": "tcp://wt-socket-proxy:2375"})
    app.state.ctx = replace(ctx, env=env)

    response = await user_client.put(
        "/api/settings", json={**NEW_VALUES, "llm_url": blocked_url}
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["field"] == "llm_url"


@pytest.mark.anyio
async def test_put_requires_https_when_llm_api_key_is_set(
    app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    env = ctx.env.model_copy(update={"llm_api_key": SecretStr("s3cret-llm")})
    app.state.ctx = replace(ctx, env=env)

    response = await user_client.put("/api/settings", json=NEW_VALUES)

    assert response.status_code == 422
    detail = response.json()["detail"][0]
    assert detail["field"] == "llm_url"
    assert "https://" in detail["message"]

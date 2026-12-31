"""Tests for GET/PUT /api/settings and POST /api/settings/llm/test."""

import asyncio
import json
import socket
from dataclasses import replace

import httpx
import pytest
import respx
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
    "alert_preset": "high",
    "traffic_alert_preset": "low",
    "uptime_interval_minutes": 60,
    "uptime_failures": 2,
    "crash_alert": False,
    "crash_wait_minutes": 15,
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
        "alert_preset": "medium",
        "traffic_alert_preset": "medium",
        "uptime_interval_minutes": 360,
        "uptime_failures": 3,
        "crash_alert": True,
        "crash_wait_minutes": 5,
    }
    # The UI shows these values in the metrics interval select.
    assert body["metrics_intervals"] == [5, 10, 15, 30, 60]
    # The UI shows these values and labels in the uptime interval select.
    assert body["uptime_intervals"] == [
        {"minutes": 30, "label": "30 min"},
        {"minutes": 60, "label": "1 h"},
        {"minutes": 360, "label": "6 h"},
        {"minutes": 720, "label": "12 h"},
        {"minutes": 1440, "label": "24 h"},
    ]
    assert [item["key"] for item in body["alert_presets"]] == [
        "off",
        "low",
        "medium",
        "high",
    ]
    # The UI shows these texts in the traffic and log alert select.
    assert body["traffic_presets"] == [
        {"key": "off", "label": "Off", "description": "No traffic or log alerts."},
        {
            "key": "low",
            "label": "Low",
            "description": (
                "Alerts only on large problems in 10 min: 20% server errors (30"
                " requests or more), p75 5× normal and at least 3.0 s, or 5.0 s with no"
                " normal (15 slow requests or more, in 3 different minutes or more), 50"
                " error lines, 100 failed logins."
            ),
        },
        {
            "key": "medium",
            "label": "Medium",
            "description": (
                "Balanced alerts in 10 min: 10% server errors (20 requests or more),"
                " p75 3× normal and at least 1.0 s, or 2.5 s with no normal (10 slow"
                " requests or more, in 3 different minutes or more), 20 error lines, 50"
                " failed logins."
            ),
        },
        {
            "key": "high",
            "label": "High",
            "description": (
                "Sensitive alerts in 10 min: 5% server errors (10 requests or more),"
                " p75 2× normal and at least 500 ms, or 2.5 s with no normal (5 slow"
                " requests or more, in 3 different minutes or more), 10 error lines, 20"
                " failed logins."
            ),
        },
    ]
    assert body["access_log"] == "No access log found. See the README."
    # The header of each Settings section shows a summary of the saved values.
    assert body["summary"] == {
        "alerts": "System: Medium · Traffic: Medium",
        "health": "Uptime every 6 h · Crash alert on",
        "checks": "Updates every 24 h · Metrics every 10 s",
        "llm": "Not set",
        "backup": "0 of 3 secrets set",
    }
    # The help of each setting shows its default.
    assert body["defaults"] == {
        "check_interval_hours": "24 h",
        "restart_count": "3",
        "restart_window_minutes": "10 min",
        "llm_url": "Not set",
        "llm_model": "Not set",
        "metrics_interval_seconds": "10 s",
        "alert_preset": "Medium",
        "traffic_alert_preset": "Medium",
        "uptime_interval_minutes": "6 h",
        "uptime_failures": "3",
        "crash_alert": "On",
        "crash_wait_minutes": "5 min",
    }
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
        # The LLM API key is in the LLM section, not in the count.
        assert response.json()["summary"]["backup"] == "3 of 3 secrets set"


@pytest.mark.anyio
async def test_put_saves_the_values(user_client: httpx.AsyncClient) -> None:
    response = await user_client.put("/api/settings", json=NEW_VALUES)

    assert response.status_code == 200
    assert response.json()["values"] == NEW_VALUES
    assert response.json()["summary"] == {
        "alerts": "System: High · Traffic: Low",
        "health": "Uptime every 1 h · Crash alert off",
        "checks": "Updates every 6 h · Metrics every 30 s",
        "llm": "qwen3:4b",
        "backup": "0 of 3 secrets set",
    }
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


@pytest.mark.anyio
async def test_llm_connection_test_succeeds_and_hides_api_key(
    app: FastAPI,
    user_client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def resolve(
        host: str, port: object, *args: object, **kwargs: object
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("172.18.0.4", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    ctx: AppContext = app.state.ctx
    env = ctx.env.model_copy(update={"llm_api_key": SecretStr("s3cret-llm")})
    app.state.ctx = replace(ctx, env=env)
    reply = httpx.Response(
        200,
        json={"choices": [{"message": {"content": json.dumps({"status": "ok"})}}]},
    )

    with respx.mock:
        route = respx.post("https://llm.example.com:11434/v1/chat/completions").mock(
            return_value=reply
        )
        response = await user_client.post(
            "/api/settings/llm/test",
            json={"llm_url": "https://llm.example.com:11434", "llm_model": "qwen3:4b"},
        )

    assert response.status_code == 200
    assert response.json()["latency_ms"] >= 0
    assert "s3cret" not in response.text
    assert route.call_count == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"llm_url": "", "llm_model": ""}, ["llm_model", "llm_url"]),
        ({"llm_url": "", "llm_model": "m"}, ["llm_url"]),
        ({"llm_url": "http://llm.example.com", "llm_model": ""}, ["llm_model"]),
    ],
)
async def test_llm_connection_test_requires_url_and_model(
    user_client: httpx.AsyncClient,
    payload: dict[str, str],
    expected: list[str],
) -> None:
    response = await user_client.post("/api/settings/llm/test", json=payload)

    assert response.status_code == 422
    fields = sorted(item["field"] for item in response.json()["detail"])
    assert fields == expected


@pytest.mark.anyio
async def test_llm_connection_test_rejects_blocked_and_http_with_key(
    app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    blocked = await user_client.post(
        "/api/settings/llm/test",
        json={"llm_url": "http://127.0.0.1:11434", "llm_model": "m"},
    )
    assert blocked.status_code == 422
    assert blocked.json()["detail"][0]["field"] == "llm_url"

    ctx: AppContext = app.state.ctx
    env = ctx.env.model_copy(update={"llm_api_key": SecretStr("s3cret-llm")})
    app.state.ctx = replace(ctx, env=env)
    insecure = await user_client.post(
        "/api/settings/llm/test",
        json={"llm_url": "http://llm.example.com:11434", "llm_model": "m"},
    )
    assert insecure.status_code == 422
    assert "https://" in insecure.json()["detail"][0]["message"]


@pytest.mark.anyio
async def test_llm_connection_test_returns_502_on_upstream_error(
    user_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def resolve(
        host: str, port: object, *args: object, **kwargs: object
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("172.18.0.4", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    with respx.mock:
        respx.post("http://llm.example.com:11434/v1/chat/completions").mock(
            return_value=httpx.Response(500)
        )
        response = await user_client.post(
            "/api/settings/llm/test",
            json={"llm_url": "http://llm.example.com:11434", "llm_model": "m"},
        )

    assert response.status_code == 502
    assert "HTTP 500" in response.json()["detail"]


@pytest.mark.anyio
async def test_llm_connection_test_requires_auth(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/settings/llm/test",
        json={"llm_url": "http://llm.example.com:11434", "llm_model": "m"},
    )

    assert response.status_code == 401

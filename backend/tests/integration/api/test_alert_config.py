"""Tests for PUT /api/containers/{name}/alert-config and the alert config in the detail."""

from collections.abc import Mapping

import httpx
import pytest
from fastapi import FastAPI
from sqlmodel import Session, select

from tests.factories import make_info
from wt.config import Settings, save_settings
from wt.context import AppContext
from wt.db.models import Container

pytestmark = pytest.mark.anyio

NO_OVERRIDES: dict[str, object] = {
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


@pytest.fixture
async def ctx(app: FastAPI) -> AppContext:
    context: AppContext = app.state.ctx
    await context.inventory.update(make_info("web"))
    return context


def saved(ctx: AppContext) -> Container:
    with Session(ctx.engine) as session:
        return session.exec(select(Container).where(Container.name == "web")).one()


async def put(client: httpx.AsyncClient, body: Mapping[str, object]) -> httpx.Response:
    return await client.put(
        "/api/containers/web/alert-config", json={**NO_OVERRIDES, **body}
    )


async def test_detail_has_the_defaults_of_the_preset(
    ctx: AppContext, user_client: httpx.AsyncClient
) -> None:
    body = (await user_client.get("/api/containers/web")).json()

    assert body["alert_config"] == {
        **NO_OVERRIDES,
        "note": None,
        "traffic_summary": "Errors on · Slow on · Logins on",
        "log_summary": "Error lines on",
        "defaults": {
            "error_percent": "Default (10%)",
            "min_requests": "Default (20)",
            "p95_ms": "Default (3× normal, at least 1.0 s)",
            "error_lines": "Default (20, and 5× normal)",
            "failed_logins": "Default (50, and 5× normal)",
        },
    }


async def test_the_defaults_when_the_preset_is_off(
    ctx: AppContext, user_client: httpx.AsyncClient
) -> None:
    save_settings(ctx.engine, Settings(traffic_alert_preset="off"))

    config = (await user_client.get("/api/containers/web")).json()["alert_config"]

    assert config["note"] == "The traffic and log alerts are off in Settings."
    assert set(config["defaults"].values()) == {"Default (off)"}
    assert config["traffic_summary"] == "Off in Settings"
    assert config["log_summary"] == "Off in Settings"


async def test_put_saves_the_overrides(
    ctx: AppContext, user_client: httpx.AsyncClient
) -> None:
    values = {
        "alert_errors": False,
        "alert_slow": True,
        "alert_error_percent": 2.5,
        "alert_min_requests": 5,
        "alert_p95_ms": 800,
        "alert_error_lines": "",
        "alert_failed_logins": 30,
    }

    response = await put(user_client, values)

    assert response.status_code == 200
    body = response.json()
    assert {key: body[key] for key in NO_OVERRIDES} == {
        **NO_OVERRIDES,
        **values,
        "alert_error_lines": None,
    }
    row = saved(ctx)
    assert (row.alert_errors, row.alert_error_percent, row.alert_p95_ms) == (
        False,
        2.5,
        800,
    )


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"alert_error_percent": 0}, "alert_error_percent"),
        ({"alert_error_percent": 101}, "alert_error_percent"),
        ({"alert_min_requests": 0}, "alert_min_requests"),
        ({"alert_p95_ms": 0}, "alert_p95_ms"),
        ({"alert_p95_ms": 600_001}, "alert_p95_ms"),
        ({"alert_error_lines": 0}, "alert_error_lines"),
        ({"alert_failed_logins": -1}, "alert_failed_logins"),
        ({"unknown": 1}, "unknown"),
    ],
)
async def test_put_bad_values_give_422(
    ctx: AppContext, user_client: httpx.AsyncClient, body: dict[str, object], field: str
) -> None:
    response = await put(user_client, body)

    assert response.status_code == 422
    assert [item["field"] for item in response.json()["detail"]] == [field]


async def test_the_summaries_show_the_saved_alerts(
    ctx: AppContext, user_client: httpx.AsyncClient
) -> None:
    values = {"alert_slow": False, "alert_log_errors": False, "alert_auth": True}

    body = (await put(user_client, values)).json()

    assert body["traffic_summary"] == "Errors on · Slow off · Logins on"
    assert body["log_summary"] == "Error lines off"


async def test_a_p95_limit_above_the_longest_p95_becomes_the_longest_p95(
    ctx: AppContext, user_client: httpx.AsyncClient
) -> None:
    response = await put(user_client, {"alert_p95_ms": "8000"})

    assert response.status_code == 200
    assert response.json()["alert_p95_ms"] == 5000
    assert saved(ctx).alert_p95_ms == 5000

    # An older WT saved a larger number: the page still opens.
    with Session(ctx.engine) as session:
        row = session.exec(select(Container).where(Container.name == "web")).one()
        row.alert_p95_ms = 8000
        session.commit()
    config = (await user_client.get("/api/containers/web")).json()["alert_config"]
    assert config["alert_p95_ms"] == 5000


async def test_put_for_an_unknown_container_gives_404(
    ctx: AppContext, user_client: httpx.AsyncClient
) -> None:
    response = await user_client.put("/api/containers/nope/alert-config", json={})

    assert response.status_code == 404

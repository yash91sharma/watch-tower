"""Tests for the health checks API: health config, uptime check and the health badge."""

from collections.abc import Mapping
from dataclasses import replace

import httpx
import pytest
from fastapi import FastAPI
from sqlmodel import Session, select

from tests.factories import make_info
from wt.clock import FakeClock
from wt.config import Settings
from wt.context import AppContext
from wt.db.models import Container
from wt.health.monitor import HealthMonitor
from wt.health.uptime import CheckResult

pytestmark = pytest.mark.anyio

URL = "http://web:8080/health"
NO_OVERRIDES = {
    "uptime_url": None,
    "uptime_interval_minutes": None,
    "uptime_failures": None,
    "crash_alert": None,
    "crash_wait_minutes": None,
}


class FakeProbe:
    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.ok = True

    async def __call__(self, url: str) -> CheckResult:
        detail = "HTTP 200" if self.ok else "HTTP 502"
        return CheckResult(ok=self.ok, detail=detail, time=self.clock.now())


@pytest.fixture
def probe(clock: FakeClock) -> FakeProbe:
    return FakeProbe(clock)


@pytest.fixture
async def ctx(app: FastAPI, probe: FakeProbe) -> AppContext:
    """A running `web` and a stopped `db`. The monitor has the fake probe."""
    context: AppContext = app.state.ctx
    infos = [
        make_info("web", docker_id="id-1", health="healthy"),
        make_info("db", docker_id="id-2", state="exited"),
    ]
    for info in infos:
        await context.inventory.update(info)
    monitor = HealthMonitor(context.engine, Settings(uptime_failures=1), probe=probe)
    monitor.on_sync(infos)
    app.state.ctx = replace(context, health=monitor)
    return app.state.ctx


def saved(ctx: AppContext, name: str = "web") -> Container:
    with Session(ctx.engine) as session:
        return session.exec(select(Container).where(Container.name == name)).one()


async def put(
    client: httpx.AsyncClient, body: Mapping[str, object], name: str = "web"
) -> httpx.Response:
    return await client.put(
        f"/api/containers/{name}/health-config", json={**NO_OVERRIDES, **body}
    )


async def test_detail_has_the_defaults_and_the_options(
    ctx: AppContext, user_client: httpx.AsyncClient
) -> None:
    body = (await user_client.get("/api/containers/web")).json()

    assert body["health_config"] == {
        **NO_OVERRIDES,
        "interval_options": [
            {"minutes": None, "label": "Default (6 h)"},
            {"minutes": 30, "label": "30 min"},
            {"minutes": 60, "label": "1 h"},
            {"minutes": 360, "label": "6 h"},
            {"minutes": 720, "label": "12 h"},
            {"minutes": 1440, "label": "24 h"},
        ],
        "failures_default_label": "Default (3)",
        "crash_alert_options": [
            {"value": None, "label": "Default (on)"},
            {"value": True, "label": "On"},
            {"value": False, "label": "Off"},
        ],
        "crash_wait_default_label": "Default (5 min)",
        "summary": "No uptime check · Crash alert on",
    }
    assert body["uptime"] is None
    # No URL: the badge shows the Docker health.
    assert (body["health"], body["health_label"]) == ("healthy", "healthy")


async def test_put_saves_the_overrides_and_gives_the_config(
    ctx: AppContext, user_client: httpx.AsyncClient
) -> None:
    values = {
        "uptime_url": f"  {URL}?full=1  ",
        "uptime_interval_minutes": 30,
        "uptime_failures": 2,
        "crash_alert": False,
        "crash_wait_minutes": 15,
    }

    response = await put(user_client, values)

    assert response.status_code == 200
    body = response.json()
    assert body["uptime_url"] == f"{URL}?full=1"
    assert body["summary"] == "Uptime every 30 min · Crash alert off"
    assert (
        body["uptime_interval_minutes"],
        body["uptime_failures"],
        body["crash_alert"],
        body["crash_wait_minutes"],
    ) == (30, 2, False, 15)
    row = saved(ctx)
    assert (row.uptime_url, row.uptime_interval_minutes, row.crash_wait_minutes) == (
        f"{URL}?full=1",
        30,
        15,
    )


async def test_put_with_nulls_clears_the_overrides(
    ctx: AppContext, user_client: httpx.AsyncClient
) -> None:
    await put(user_client, {"uptime_url": URL, "uptime_failures": 2})

    response = await put(user_client, {"uptime_url": ""})

    assert response.status_code == 200
    assert saved(ctx).uptime_url is None
    assert saved(ctx).uptime_failures is None


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"uptime_url": "ftp://web/health"}, "uptime_url"),
        ({"uptime_url": "web:8080"}, "uptime_url"),
        ({"uptime_url": "http://user:pass@web/health"}, "uptime_url"),
        ({"uptime_url": "http://web/#frag"}, "uptime_url"),
        ({"uptime_url": "http://web/" + "x" * 500}, "uptime_url"),
        ({"uptime_interval_minutes": 45}, "uptime_interval_minutes"),
        ({"uptime_failures": 0}, "uptime_failures"),
        ({"uptime_failures": 11}, "uptime_failures"),
        ({"crash_wait_minutes": 0}, "crash_wait_minutes"),
        ({"crash_wait_minutes": 1441}, "crash_wait_minutes"),
        ({"unknown": 1}, "unknown"),
    ],
)
async def test_put_bad_values_give_422(
    ctx: AppContext, user_client: httpx.AsyncClient, body: dict[str, object], field: str
) -> None:
    response = await put(user_client, body)

    assert response.status_code == 422
    assert [item["field"] for item in response.json()["detail"]] == [field]
    assert saved(ctx).uptime_url is None


@pytest.mark.parametrize(
    "url", ["http://localhost:8080/", "http://127.0.0.1/", "http://169.254.169.254/"]
)
async def test_put_a_blocked_host_gives_422(
    ctx: AppContext, user_client: httpx.AsyncClient, url: str
) -> None:
    response = await put(user_client, {"uptime_url": url})

    assert response.status_code == 422
    assert response.json()["detail"] == [
        {"field": "uptime_url", "message": "This host is not allowed"}
    ]


async def test_put_for_an_unknown_container_gives_404(
    ctx: AppContext, user_client: httpx.AsyncClient
) -> None:
    response = await put(user_client, {}, name="nope")

    assert response.status_code == 404


async def test_uptime_check_runs_now_and_sets_the_badge(
    ctx: AppContext, user_client: httpx.AsyncClient, probe: FakeProbe, clock: FakeClock
) -> None:
    await put(user_client, {"uptime_url": URL})
    probe.ok = False

    response = await user_client.post("/api/containers/web/uptime-check")

    assert response.status_code == 200
    assert response.json() == {
        "state": "down",
        "label": "Down",
        "detail": "HTTP 502",
        "last_checked": clock.now().isoformat().replace("+00:00", "Z"),
    }
    body = (await user_client.get("/api/containers/web")).json()
    assert body["uptime"]["state"] == "down"
    assert (body["health"], body["health_label"]) == ("unhealthy", "Down")
    group = (await user_client.get("/api/containers")).json()[0]
    web = next(item for item in group["containers"] if item["name"] == "web")
    assert (web["health"], web["health_label"]) == ("unhealthy", "Down")


async def test_a_pending_check_shows_starting_and_up_shows_healthy(
    ctx: AppContext, user_client: httpx.AsyncClient
) -> None:
    await put(user_client, {"uptime_url": URL})
    await ctx.health.tick()

    pending = (await user_client.get("/api/containers/web")).json()
    await user_client.post("/api/containers/web/uptime-check")
    up = (await user_client.get("/api/containers/web")).json()

    assert (pending["health"], pending["health_label"]) == (
        "starting",
        "Uptime pending",
    )
    assert pending["uptime"] == {
        "state": "pending",
        "label": "Uptime pending",
        "detail": None,
        "last_checked": None,
    }
    assert (up["health"], up["health_label"]) == ("healthy", "Up")


@pytest.mark.parametrize("name", ["web", "db"])
async def test_uptime_check_with_no_url_or_not_running_gives_409(
    ctx: AppContext, user_client: httpx.AsyncClient, name: str
) -> None:
    if name == "db":
        await put(user_client, {"uptime_url": URL}, name="db")

    response = await user_client.post(f"/api/containers/{name}/uptime-check")

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "The container has no uptime URL, or it does not run."
    )


async def test_uptime_check_of_an_unknown_container_gives_404(
    ctx: AppContext, user_client: httpx.AsyncClient
) -> None:
    response = await user_client.post("/api/containers/nope/uptime-check")

    assert response.status_code == 404


async def test_a_stopped_container_with_a_check_shows_not_running(
    ctx: AppContext, user_client: httpx.AsyncClient
) -> None:
    await put(user_client, {"uptime_url": URL}, name="db")
    await ctx.health.tick()

    body = (await user_client.get("/api/containers/db")).json()

    assert (body["health"], body["health_label"]) == ("none", "not running")
    assert body["uptime"]["state"] == "pending"


async def test_put_accepts_the_form_text(
    ctx: AppContext, user_client: httpx.AsyncClient
) -> None:
    # The form sends the text of each input. An empty text is the default (None).
    form = {
        "uptime_url": URL,
        "uptime_interval_minutes": "720",
        "uptime_failures": "",
        "crash_alert": "false",
        "crash_wait_minutes": "",
    }

    response = await user_client.put("/api/containers/web/health-config", json=form)

    assert response.status_code == 200
    row = saved(ctx)
    assert (
        row.uptime_interval_minutes,
        row.uptime_failures,
        row.crash_alert,
        row.crash_wait_minutes,
    ) == (720, None, False, None)
    empty = {key: "" for key in form}
    response = await user_client.put("/api/containers/web/health-config", json=empty)
    assert response.status_code == 200
    assert saved(ctx).crash_alert is None

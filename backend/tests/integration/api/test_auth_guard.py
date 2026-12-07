"""Tests for the auth guard: all /api routes need a split-token session, except public ones."""

import re
from datetime import timedelta

import httpx
import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.routing import APIRoute
from sqlmodel import Session, select

from wt.api.deps import require_session
from wt.auth import sessions
from wt.clock import FakeClock
from wt.context import AppContext
from wt.db.models import AuthSession

PUBLIC = re.compile(r"^/api/(health|auth/(?!keepalive$).*)$")


def add_dummy_routes(app: FastAPI) -> None:
    router = APIRouter(prefix="/api", dependencies=[Depends(require_session)])

    @router.get("/test/dummy")
    def dummy_get() -> dict[str, bool]:
        return {"ok": True}

    @router.post("/test/dummy")
    def dummy_post() -> dict[str, bool]:
        return {"ok": True}

    app.include_router(router)


@pytest.mark.anyio
async def test_dummy_route_gives_401_with_no_credentials(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    add_dummy_routes(app)

    response = await client.get("/api/test/dummy")

    assert response.status_code == 401
    assert response.json() == {"error": "Unauthorized", "detail": "Log in first"}


@pytest.mark.anyio
async def test_dummy_route_gives_401_with_missing_or_mismatched_half(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    add_dummy_routes(app)
    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    tab, _ = sessions.create_session(ctx.engine, browser)

    # Cookie alone without Bearer token -> 401.
    client.cookies.set(sessions.BROWSER_COOKIE, browser)
    assert (await client.get("/api/test/dummy")).status_code == 401

    # Bearer alone without cookie -> 401.
    client.cookies.clear()
    assert (
        await client.get("/api/test/dummy", headers={"Authorization": f"Bearer {tab}"})
    ).status_code == 401

    # Mismatched cookie -> 401.
    client.cookies.set(sessions.BROWSER_COOKIE, sessions.new_browser_token())
    response = await client.get(
        "/api/test/dummy", headers={"Authorization": f"Bearer {tab}"}
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Log in first"


@pytest.mark.anyio
async def test_get_is_read_only_and_post_extends_expiry(
    app: FastAPI, client: httpx.AsyncClient, clock: FakeClock
) -> None:
    add_dummy_routes(app)
    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    tab, initial_expiry = sessions.create_session(ctx.engine, browser)
    client.cookies.set(sessions.BROWSER_COOKIE, browser)
    headers = {"Authorization": f"Bearer {tab}"}

    # GET does not extend session expiry and does not re-set the cookie.
    clock.advance(timedelta(minutes=2).total_seconds())
    get_res = await client.get("/api/test/dummy", headers=headers)
    assert get_res.status_code == 200
    assert "set-cookie" not in get_res.headers
    with Session(ctx.engine) as session:
        assert session.exec(select(AuthSession)).one().expires == initial_expiry

    # POST (user write) extends expiry.
    post_res = await client.post("/api/test/dummy", headers=headers)
    assert post_res.status_code == 200
    with Session(ctx.engine) as session:
        assert (
            session.exec(select(AuthSession)).one().expires
            == clock.now() + sessions.MAX_IDLE
        )


@pytest.mark.anyio
async def test_old_session_gives_401_after_logout(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    add_dummy_routes(app)
    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    tab, _ = sessions.create_session(ctx.engine, browser)
    client.cookies.set(sessions.BROWSER_COOKIE, browser)
    headers = {"Authorization": f"Bearer {tab}"}

    assert (await client.post("/api/auth/logout", headers=headers)).status_code == 204
    assert (await client.get("/api/test/dummy", headers=headers)).status_code == 401


def protected_routes(app: FastAPI) -> list[tuple[str, str]]:
    """(method, path) for each /api route that is not public. Path params get a value."""
    result: list[tuple[str, str]] = []
    for route in app.routes:
        if not isinstance(route, APIRoute) or not route.path.startswith("/api"):
            continue
        if PUBLIC.match(route.path):
            continue
        path = re.sub(r"\{[^}]+\}", "x", route.path)
        result.extend((method, path) for method in sorted(route.methods or ()))
    return result


@pytest.mark.anyio
async def test_each_route_that_is_not_public_gives_401_with_no_credentials(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    for method, path in protected_routes(app):
        response = await client.request(method, path)
        assert response.status_code == 401, f"{method} {path}"


@pytest.mark.anyio
async def test_docs_and_openapi_are_not_served(app: FastAPI) -> None:
    assert app.docs_url is None
    assert app.redoc_url is None
    assert app.openapi_url is None

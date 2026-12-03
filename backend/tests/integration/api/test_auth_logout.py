"""Tests for POST /api/auth/logout."""

import httpx
import pytest
from fastapi import FastAPI
from sqlmodel import Session, select

from wt.auth import sessions
from wt.context import AppContext
from wt.db.models import AuthSession


@pytest.mark.anyio
async def test_single_tab_logout_deletes_only_current_tab_and_keeps_browser_cookie(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    tab_one, _ = sessions.create_session(ctx.engine, browser)
    tab_two, _ = sessions.create_session(ctx.engine, browser)
    client.cookies.set(sessions.BROWSER_COOKIE, browser)

    response = await client.post(
        "/api/auth/logout", headers={"Authorization": f"Bearer {tab_one}"}
    )

    assert response.status_code == 204
    set_cookies = response.headers.get_list("set-cookie")
    assert all(not c.startswith("wt_browser=") for c in set_cookies)
    assert any(c.startswith('wt_session="";') for c in set_cookies)
    assert (
        await client.get(
            "/api/auth/state", headers={"Authorization": f"Bearer {tab_one}"}
        )
    ).json()["logged_in"] is False
    assert (
        await client.get(
            "/api/auth/state", headers={"Authorization": f"Bearer {tab_two}"}
        )
    ).json()["logged_in"] is True


@pytest.mark.anyio
async def test_logout_with_no_or_unknown_credentials_is_ok(
    client: httpx.AsyncClient,
) -> None:
    assert (await client.post("/api/auth/logout")).status_code == 204
    client.cookies.set(sessions.BROWSER_COOKIE, sessions.new_browser_token())
    assert (
        await client.post(
            "/api/auth/logout", headers={"Authorization": "Bearer unknown-token"}
        )
    ).status_code == 204


@pytest.mark.anyio
async def test_logout_all_deletes_every_session_and_clears_browser_cookie(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    first, _ = sessions.create_session(ctx.engine, browser)
    second, _ = sessions.create_session(ctx.engine, browser)
    client.cookies.set(sessions.BROWSER_COOKIE, browser)

    response = await client.post(
        "/api/auth/logout?all=true", headers={"Authorization": f"Bearer {first}"}
    )

    assert response.status_code == 204
    set_cookies = response.headers.get_list("set-cookie")
    assert any(c.startswith('wt_browser="";') for c in set_cookies)
    with Session(ctx.engine) as session:
        assert session.exec(select(AuthSession)).first() is None
    browser_hash = sessions.hash_token(browser)
    assert (
        sessions.is_session_valid(ctx.engine, browser_hash, sessions.hash_token(first))
        is False
    )
    assert (
        sessions.is_session_valid(ctx.engine, browser_hash, sessions.hash_token(second))
        is False
    )


@pytest.mark.anyio
async def test_logout_all_without_valid_session_keeps_other_sessions(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    active, _ = sessions.create_session(ctx.engine, browser)

    assert (await client.post("/api/auth/logout?all=true")).status_code == 204
    client.cookies.set(sessions.BROWSER_COOKIE, browser)
    assert (
        await client.post(
            "/api/auth/logout?all=true", headers={"Authorization": "Bearer bad-token"}
        )
    ).status_code == 204

    assert (
        sessions.is_session_valid(
            ctx.engine, sessions.hash_token(browser), sessions.hash_token(active)
        )
        is True
    )

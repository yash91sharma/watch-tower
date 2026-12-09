"""Tests for `wt reset-admin`: reset, then restart WT."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import APIRouter, Depends, FastAPI
from pyotp.totp import TOTP
from sqlmodel import Session, select

from wt.api.deps import require_session
from wt.cli import main
from wt.clock import now
from wt.config import Env
from wt.context import AppContext
from wt.db.models import Admin, AuthSession, McpToken, Passkey, PushSubscription
from wt.main import create_app

PASSWORD = "a long admin password"


@asynccontextmanager
async def running_wt(
    data_dir: Path,
) -> AsyncGenerator[tuple[FastAPI, httpx.AsyncClient]]:
    """Start WT with a protected test route. Stop it at the end."""
    app = create_app(Env(data_dir=data_dir), workers=[])
    router = APIRouter(prefix="/api", dependencies=[Depends(require_session)])
    router.add_api_route("/test/dummy", lambda: {"ok": True})
    app.include_router(router)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="https://wt"
        ) as client:
            yield app, client


async def set_up_admin(app: FastAPI, client: httpx.AsyncClient) -> tuple[str, str]:
    """Set up the admin. Give `(browser_cookie, tab_token)`."""
    ctx: AppContext = app.state.ctx
    token = ctx.setup_token.value
    assert token is not None
    begin = await client.post("/api/auth/setup/begin", json={"token": token})
    code = TOTP(begin.json()["totp_secret"]).now()
    finish = await client.post(
        "/api/auth/setup/finish",
        json={"token": token, "password": PASSWORD, "totp_code": code},
    )
    browser_token = client.cookies.get("wt_browser")
    assert browser_token is not None
    tab_token: str = finish.json()["tab_token"]
    return browser_token, tab_token


@pytest.mark.anyio
async def test_reset_then_restart_gives_setup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    data_dir = tmp_path / "data"
    async with running_wt(data_dir) as (app, client):
        old_browser, old_tab = await set_up_admin(app, client)
        assert (
            await client.get(
                "/api/test/dummy", headers={"Authorization": f"Bearer {old_tab}"}
            )
        ).status_code == 200
        for _ in range(5):
            await client.post(
                "/api/auth/login", json={"password": "wrong", "totp_code": "1"}
            )
        ctx: AppContext = app.state.ctx
        assert ctx.login_limit.retry_after() is not None
        with Session(ctx.engine) as session:
            session.add(
                PushSubscription(
                    endpoint_hash="h1",
                    endpoint="https://fcm.googleapis.com/fcm/send/1",
                    p256dh="p",
                    auth="a",
                    label="Pixel",
                    created=now(),
                )
            )
            session.add(
                Passkey(
                    credential_id="dGVzdC1jcmVkLTE",
                    public_key="cHVibGljLWtleS0x",
                    sign_count=0,
                    rp_id="wt",
                    transports=["internal"],
                    backed_up=True,
                    label="Pixel 10 Pro",
                    created=now(),
                )
            )
            session.add(
                McpToken(
                    token_hash="m" * 64,
                    token_prefix="wtm_test01",
                    label="Open WebUI",
                    allow_logs=False,
                    created=now(),
                )
            )
            session.commit()

    monkeypatch.setenv("WT_DATA_DIR", str(data_dir))
    main(["reset-admin"])
    assert (
        "Restart WT (docker restart wt). Then get the setup token from the WT log."
        in (capsys.readouterr().out)
    )

    caplog.clear()
    async with running_wt(data_dir) as (app, client):
        ctx = app.state.ctx
        assert ctx.setup_token.value is not None
        assert ctx.setup_token.value in caplog.text
        assert ctx.login_limit.retry_after() is None
        state = await client.get("/api/auth/state")
        assert state.json() == {
            "setup_required": True,
            "logged_in": False,
            "has_passkeys": False,
            "idle_timeout_seconds": 300,
            "expires_at": None,
        }
        client.cookies.set("wt_browser", old_browser)
        assert (
            await client.get(
                "/api/test/dummy", headers={"Authorization": f"Bearer {old_tab}"}
            )
        ).status_code == 401
        with Session(ctx.engine) as session:
            assert session.exec(select(Admin)).first() is None
            assert session.exec(select(AuthSession)).first() is None
            assert session.exec(select(PushSubscription)).first() is None
            assert session.exec(select(Passkey)).first() is None
            assert session.exec(select(McpToken)).first() is None

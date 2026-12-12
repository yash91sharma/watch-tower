"""Tests for POST /api/auth/login (clock)."""

from dataclasses import replace
from datetime import timedelta

import httpx
import pytest
from argon2 import PasswordHasher, Type
from fastapi import FastAPI
from pydantic import SecretStr
from pyotp.totp import TOTP
from sqlmodel import Session, select

from wt.auth import sessions, totp
from wt.auth.password import hash_password
from wt.clock import FakeClock
from wt.context import AppContext
from wt.crypto import ENCRYPTED_PREFIX
from wt.db.models import ADMIN_ID, Admin, AuthSession

PASSWORD = "a long admin password"
SECRET = totp.new_secret()
FAILURE = {
    "error": "Unauthorized",
    "detail": "The password or the TOTP code is not correct",
}


@pytest.fixture
def admin(app: FastAPI) -> None:
    ctx: AppContext = app.state.ctx
    with Session(ctx.engine) as session:
        session.add(
            Admin(
                id=ADMIN_ID,
                password_hash=hash_password(PASSWORD),
                totp_secret=SECRET,
                last_totp_step=0,
            )
        )
        session.commit()


def code_now(clock: FakeClock) -> str:
    return TOTP(SECRET).at(clock.now())


def wrong_code(clock: FakeClock) -> str:
    return "000000" if code_now(clock) != "000000" else "111111"


async def login(client: httpx.AsyncClient, password: str, code: str) -> httpx.Response:
    return await client.post(
        "/api/auth/login", json={"password": password, "totp_code": code}
    )


@pytest.mark.anyio
@pytest.mark.usefixtures("admin")
async def test_good_login_sets_browser_cookie_returns_tab_token_and_reuses_browser(
    client: httpx.AsyncClient, clock: FakeClock
) -> None:
    response = await login(client, PASSWORD, code_now(clock))

    assert response.status_code == 200
    body = response.json()
    assert body["setup_required"] is False
    assert body["logged_in"] is True
    assert body["has_passkeys"] is False
    assert body["idle_timeout_seconds"] == 300
    assert body["expires_at"] == (
        clock.now() + timedelta(minutes=5)
    ).isoformat().replace("+00:00", "Z")
    tab_one = body["tab_token"]
    assert len(tab_one) >= 43

    set_cookies = response.headers.get_list("set-cookie")
    assert any(c.startswith("wt_browser=") and "Max-Age" not in c for c in set_cookies)
    assert any(c.startswith('wt_session="";') for c in set_cookies)
    browser_cookie = client.cookies.get(sessions.BROWSER_COOKIE)
    assert browser_cookie is not None

    # Without Bearer header (new tab), state reports logged_in=False.
    assert (await client.get("/api/auth/state")).json()["logged_in"] is False

    # With Bearer header, state reports logged_in=True and expires_at.
    state = await client.get(
        "/api/auth/state", headers={"Authorization": f"Bearer {tab_one}"}
    )
    assert state.json() == {
        "setup_required": False,
        "logged_in": True,
        "has_passkeys": False,
        "idle_timeout_seconds": 300,
        "expires_at": body["expires_at"],
    }

    # Logging in on a second tab reuses the existing wt_browser cookie and keeps tab 1 alive.
    clock.advance(30)
    second = await login(client, PASSWORD, code_now(clock))
    assert second.status_code == 200
    assert client.cookies.get(sessions.BROWSER_COOKIE) == browser_cookie
    tab_two = second.json()["tab_token"]
    assert tab_two != tab_one
    assert (
        await client.get(
            "/api/auth/state", headers={"Authorization": f"Bearer {tab_one}"}
        )
    ).json()["logged_in"] is True
    assert (
        await client.get(
            "/api/auth/state", headers={"Authorization": f"Bearer {tab_two}"}
        )
    ).json()["logged_in"] is True


@pytest.mark.anyio
@pytest.mark.usefixtures("admin")
async def test_wrong_password_fails(
    client: httpx.AsyncClient, clock: FakeClock
) -> None:
    response = await login(client, "a wrong password", code_now(clock))

    assert response.status_code == 401
    assert response.json() == FAILURE
    assert "set-cookie" not in response.headers


@pytest.mark.anyio
@pytest.mark.usefixtures("admin")
async def test_wrong_code_fails_with_the_same_message(
    client: httpx.AsyncClient, clock: FakeClock
) -> None:
    response = await login(client, PASSWORD, wrong_code(clock))

    assert response.status_code == 401
    assert response.json() == FAILURE


@pytest.mark.anyio
@pytest.mark.usefixtures("admin")
async def test_a_code_works_only_once(
    client: httpx.AsyncClient, clock: FakeClock
) -> None:
    code = code_now(clock)

    assert (await login(client, PASSWORD, code)).status_code == 200
    assert (await login(client, PASSWORD, code)).status_code == 401


@pytest.mark.anyio
@pytest.mark.usefixtures("admin")
async def test_6th_attempt_gets_429_and_login_works_after_15_minutes(
    client: httpx.AsyncClient, clock: FakeClock
) -> None:
    for _ in range(5):
        assert (
            await login(client, "a wrong password", code_now(clock))
        ).status_code == 401

    blocked = await login(client, PASSWORD, code_now(clock))
    assert blocked.status_code == 429
    assert blocked.headers["retry-after"] == "900"

    clock.advance(15 * 60)
    assert (await login(client, PASSWORD, code_now(clock))).status_code == 200


@pytest.mark.anyio
async def test_login_before_setup_gives_409(
    client: httpx.AsyncClient, clock: FakeClock
) -> None:
    response = await login(client, PASSWORD, code_now(clock))

    assert response.status_code == 409


@pytest.mark.anyio
async def test_the_setup_code_fails_at_login(
    app: FastAPI, client: httpx.AsyncClient, clock: FakeClock
) -> None:
    ctx: AppContext = app.state.ctx
    token = ctx.setup_token.value
    assert token is not None
    secret = (await client.post("/api/auth/setup/begin", json={"token": token})).json()[
        "totp_secret"
    ]
    code = TOTP(secret).at(clock.now())
    finish = await client.post(
        "/api/auth/setup/finish",
        json={"token": token, "password": PASSWORD, "totp_code": code},
    )
    assert finish.status_code == 200

    assert (await login(client, PASSWORD, code)).status_code == 401


@pytest.mark.anyio
@pytest.mark.usefixtures("admin")
async def test_concurrent_login_gets_429(
    app: FastAPI, client: httpx.AsyncClient, clock: FakeClock
) -> None:
    ctx: AppContext = app.state.ctx
    with ctx.login_limit.attempt() as acquired:
        assert acquired is True
        response = await login(client, PASSWORD, code_now(clock))

    assert response.status_code == 429
    assert response.headers["retry-after"] == "1"


@pytest.mark.anyio
@pytest.mark.usefixtures("admin")
async def test_auth_state_does_not_extend_and_keepalive_extends_session(
    app: FastAPI, client: httpx.AsyncClient, clock: FakeClock
) -> None:
    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    tab, before = sessions.create_session(ctx.engine, browser)
    client.cookies.set(sessions.BROWSER_COOKIE, browser)
    headers = {"Authorization": f"Bearer {tab}"}

    clock.advance(timedelta(minutes=2).total_seconds())
    state = await client.get("/api/auth/state", headers=headers)

    assert state.json()["logged_in"] is True
    with Session(ctx.engine) as session:
        assert session.exec(select(AuthSession)).one().expires == before

    keepalive = await client.post("/api/auth/keepalive", headers=headers)
    assert keepalive.status_code == 200
    expected = clock.now() + timedelta(minutes=5)
    assert keepalive.json() == {
        "expires_at": expected.isoformat().replace("+00:00", "Z"),
        "idle_timeout_seconds": 300,
    }
    with Session(ctx.engine) as session:
        assert session.exec(select(AuthSession)).one().expires == expected

    # Missing Bearer header returns 401 on keepalive.
    assert (await client.post("/api/auth/keepalive")).status_code == 401

    # After 5 minutes idle, keepalive returns 401.
    clock.advance(timedelta(minutes=5).total_seconds())
    assert (
        await client.post("/api/auth/keepalive", headers=headers)
    ).status_code == 401


@pytest.mark.anyio
async def test_setup_and_login_encrypt_totp_secret_with_secret_key(
    app: FastAPI, client: httpx.AsyncClient, clock: FakeClock
) -> None:
    ctx: AppContext = app.state.ctx
    key = SecretStr("my-totp-key")
    app.state.ctx = replace(ctx, env=ctx.env.model_copy(update={"secret_key": key}))
    token = ctx.setup_token.value
    assert token is not None

    secret = (await client.post("/api/auth/setup/begin", json={"token": token})).json()[
        "totp_secret"
    ]
    finish = await client.post(
        "/api/auth/setup/finish",
        json={
            "token": token,
            "password": PASSWORD,
            "totp_code": TOTP(secret).at(clock.now()),
        },
    )
    assert finish.status_code == 200
    with Session(ctx.engine) as session:
        stored = session.exec(select(Admin)).one().totp_secret
    assert stored.startswith(ENCRYPTED_PREFIX)
    assert secret not in stored

    clock.advance(30)
    assert (
        await login(client, PASSWORD, TOTP(secret).at(clock.now()))
    ).status_code == 200

    # Wrong key fails cleanly with 500 instead of leaking or silently authenticating.
    app.state.ctx = replace(
        app.state.ctx,
        env=app.state.ctx.env.model_copy(update={"secret_key": SecretStr("wrong")}),
    )
    clock.advance(30)
    assert (
        await login(client, PASSWORD, TOTP(secret).at(clock.now()))
    ).status_code == 500


@pytest.mark.anyio
async def test_login_rehashes_legacy_password_only_after_full_auth(
    app: FastAPI, client: httpx.AsyncClient, clock: FakeClock
) -> None:
    ctx: AppContext = app.state.ctx
    legacy_hash = PasswordHasher(
        time_cost=2, memory_cost=19 * 1024, parallelism=1, type=Type.ID
    ).hash(PASSWORD)
    with Session(ctx.engine) as session:
        session.add(
            Admin(
                id=ADMIN_ID,
                password_hash=legacy_hash,
                totp_secret=SECRET,
                last_totp_step=0,
            )
        )
        session.commit()

    # Wrong TOTP does not upgrade the stored hash.
    assert (await login(client, PASSWORD, wrong_code(clock))).status_code == 401
    with Session(ctx.engine) as session:
        assert session.exec(select(Admin)).one().password_hash == legacy_hash

    # Valid password + TOTP logs in and upgrades the hash in place.
    assert (await login(client, PASSWORD, code_now(clock))).status_code == 200
    with Session(ctx.engine) as session:
        upgraded = session.exec(select(Admin)).one().password_hash
    assert upgraded.startswith("$argon2id$v=19$m=65536,t=3,p=1$")

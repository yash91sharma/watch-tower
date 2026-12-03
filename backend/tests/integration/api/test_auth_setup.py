"""Tests for the setup API: /api/auth/state and /api/auth/setup/*."""

import httpx
import pytest
from fastapi import FastAPI
from pyotp.totp import TOTP
from sqlalchemy import Engine
from sqlmodel import Session, select

from wt.clock import FakeClock
from wt.context import AppContext
from wt.db.models import Admin

PASSWORD = "a long admin password"


def ctx_of(app: FastAPI) -> AppContext:
    return app.state.ctx


def token_of(app: FastAPI) -> str:
    value = ctx_of(app).setup_token.value
    assert value is not None
    return value


async def begin(client: httpx.AsyncClient, token: str) -> httpx.Response:
    return await client.post("/api/auth/setup/begin", json={"token": token})


async def finish(
    client: httpx.AsyncClient, token: str, code: str, password: str = PASSWORD
) -> httpx.Response:
    return await client.post(
        "/api/auth/setup/finish",
        json={"token": token, "password": password, "totp_code": code},
    )


async def full_setup(app: FastAPI, client: httpx.AsyncClient) -> httpx.Response:
    token = token_of(app)
    secret = (await begin(client, token)).json()["totp_secret"]
    return await finish(client, token, TOTP(secret).now())


@pytest.mark.anyio
async def test_state_before_setup(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/auth/state")

    assert response.json() == {
        "setup_required": True,
        "logged_in": False,
        "has_passkeys": False,
        "idle_timeout_seconds": 300,
        "expires_at": None,
    }


@pytest.mark.anyio
async def test_begin_gives_secret_uri_and_qr_code(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    response = await begin(client, token_of(app))

    assert response.status_code == 200
    body = response.json()
    assert body["otpauth_uri"].startswith("otpauth://totp/")
    assert f"secret={body['totp_secret']}" in body["otpauth_uri"]
    assert body["qr_svg"].startswith("<svg")


@pytest.mark.anyio
async def test_full_flow(app: FastAPI, client: httpx.AsyncClient) -> None:
    response = await full_setup(app, client)

    assert response.status_code == 200
    body = response.json()
    assert body["setup_required"] is False
    assert body["logged_in"] is True
    assert body["has_passkeys"] is False
    assert body["idle_timeout_seconds"] == 300
    assert body["expires_at"] is not None
    tab_token = body["tab_token"]
    assert len(tab_token) >= 43
    cookies = response.headers.get_list("set-cookie")
    assert any(
        c.startswith("wt_browser=") and "HttpOnly" in c and "Max-Age" not in c
        for c in cookies
    )
    assert ctx_of(app).setup_token.value is None

    state = await client.get(
        "/api/auth/state", headers={"Authorization": f"Bearer {tab_token}"}
    )
    assert state.json() == {
        "setup_required": False,
        "logged_in": True,
        "has_passkeys": False,
        "idle_timeout_seconds": 300,
        "expires_at": body["expires_at"],
    }


@pytest.mark.anyio
async def test_setup_saves_the_admin_with_the_matched_step(
    app: FastAPI, client: httpx.AsyncClient, clock: FakeClock
) -> None:
    token = token_of(app)
    secret = (await begin(client, token)).json()["totp_secret"]
    # The fake clock does not move, so the code stays in one TOTP step.
    await finish(client, token, TOTP(secret).at(clock.now()))

    with Session(ctx_of(app).engine) as session:
        admin = session.exec(select(Admin)).one()
    assert admin.totp_secret == secret
    assert admin.password_hash.startswith("$argon2id$")
    assert PASSWORD not in admin.password_hash
    assert admin.last_totp_step == int(clock.now().timestamp()) // 30


@pytest.mark.anyio
async def test_wrong_token_gives_403(client: httpx.AsyncClient) -> None:
    assert (await begin(client, "wrong")).status_code == 403
    assert (await finish(client, "wrong", "123456")).status_code == 403


@pytest.mark.anyio
async def test_wrong_code_fails(app: FastAPI, client: httpx.AsyncClient) -> None:
    token = token_of(app)
    secret = (await begin(client, token)).json()["totp_secret"]
    wrong = "000000" if TOTP(secret).now() != "000000" else "111111"

    response = await finish(client, token, wrong)

    assert response.status_code == 400
    assert ctx_of(app).setup_token.value == token


@pytest.mark.anyio
async def test_finish_before_begin_fails(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    response = await finish(client, token_of(app), "123456")

    assert response.status_code == 400


@pytest.mark.anyio
async def test_short_password_gives_a_field_error(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    token = token_of(app)
    secret = (await begin(client, token)).json()["totp_secret"]

    response = await finish(client, token, TOTP(secret).now(), password="short")

    assert response.status_code == 422
    assert [item["field"] for item in response.json()["detail"]] == ["password"]


@pytest.mark.anyio
async def test_second_setup_gives_409(app: FastAPI, client: httpx.AsyncClient) -> None:
    token = token_of(app)
    await full_setup(app, client)

    assert (await begin(client, token)).status_code == 409
    assert (await finish(client, token, "123456")).status_code == 409


@pytest.mark.anyio
async def test_blocked_after_5_failures_gives_429(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    for _ in range(5):
        assert (await begin(client, "wrong")).status_code == 403

    response = await begin(client, token_of(app))

    assert response.status_code == 429
    assert int(response.headers["retry-after"]) == 900


@pytest.mark.anyio
async def test_admin_saved_by_another_request_gives_409(
    app: FastAPI, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Two setup requests pass the admin check. The second save fails on the admin key.
    token = token_of(app)
    secret = (await begin(client, token)).json()["totp_secret"]

    def no_admin(engine: Engine) -> bool:
        return False

    monkeypatch.setattr("wt.api.auth.has_admin", no_admin)
    with Session(ctx_of(app).engine) as session:
        session.add(
            Admin(id=1, password_hash="x", totp_secret=secret, last_totp_step=0)
        )
        session.commit()

    response = await finish(client, token, TOTP(secret).now())

    assert response.status_code == 409
    assert "set-cookie" not in response.headers


@pytest.mark.anyio
async def test_concurrent_setup_gets_429(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    with ctx_of(app).login_limit.attempt() as acquired:
        assert acquired is True
        begin_res = await begin(client, token_of(app))
        finish_res = await finish(client, token_of(app), "123456")

    assert begin_res.status_code == 429
    assert begin_res.headers["retry-after"] == "1"
    assert finish_res.status_code == 429
    assert finish_res.headers["retry-after"] == "1"

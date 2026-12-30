"""Tests for step-up re-authentication (/api/auth/reauth/*) and enforcement on security routes."""

from datetime import timedelta

import httpx
import pytest
from argon2 import PasswordHasher, Type
from fastapi import FastAPI
from pyotp.totp import TOTP
from sqlmodel import Session, select

from tests.webauthn_fake import FakeAuthenticator
from wt.api.deps import REAUTH_HEADER
from wt.auth import sessions, totp
from wt.auth.password import hash_password
from wt.clock import FakeClock
from wt.context import AppContext
from wt.db.models import ADMIN_ID, Admin, Passkey

PASSWORD = "a long admin password"
SECRET = totp.new_secret()
ORIGIN_HEADERS = {"Origin": "https://wt"}


def _seed_admin(app: FastAPI, *, password_hash: str | None = None) -> Admin:
    ctx: AppContext = app.state.ctx
    admin = Admin(
        id=ADMIN_ID,
        password_hash=password_hash or hash_password(PASSWORD),
        totp_secret=SECRET,
        last_totp_step=0,
    )
    with Session(ctx.engine) as session:
        session.add(admin)
        session.commit()
        session.refresh(admin)
    return admin


def _code_now(clock: FakeClock) -> str:
    return TOTP(SECRET).at(clock.now())


def _wrong_code(clock: FakeClock) -> str:
    return "000000" if _code_now(clock) != "000000" else "111111"


async def _age_session(user_client: httpx.AsyncClient, clock: FakeClock) -> None:
    """Keep the session alive past the 5-minute step-up window."""
    clock.advance(timedelta(minutes=3).total_seconds())
    assert (await user_client.post("/api/auth/keepalive")).status_code == 200
    clock.advance(timedelta(minutes=3).total_seconds())
    assert (await user_client.post("/api/auth/keepalive")).status_code == 200


@pytest.mark.anyio
async def test_reauth_routes_require_active_session(
    client: httpx.AsyncClient,
) -> None:
    assert (
        await client.post(
            "/api/auth/reauth/password",
            json={"password": PASSWORD, "totp_code": "123456"},
        )
    ).status_code == 401
    assert (
        await client.post("/api/auth/reauth/passkey/begin", headers=ORIGIN_HEADERS)
    ).status_code == 401
    assert (
        await client.post(
            "/api/auth/reauth/passkey/finish",
            json={
                "id": "x",
                "rawId": "x",
                "type": "public-key",
                "response": {
                    "clientDataJSON": "x",
                    "authenticatorData": "x",
                    "signature": "x",
                },
            },
        )
    ).status_code == 401


@pytest.mark.anyio
async def test_step_up_blocks_aged_passkey_and_mcp_mutations_until_password_reauth(
    clock: FakeClock, app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    legacy_hash = PasswordHasher(
        time_cost=2, memory_cost=19 * 1024, parallelism=1, type=Type.ID
    ).hash(PASSWORD)
    _seed_admin(app, password_hash=legacy_hash)

    # Create one MCP token and one passkey while freshly verified.
    created_tok = await user_client.post("/api/mcp-tokens", json={"label": "Agent"})
    assert created_tok.status_code == 201
    token_id = created_tok.json()["token"]["id"]

    begin = await user_client.post("/api/passkeys/begin", headers=ORIGIN_HEADERS)
    assert begin.status_code == 200
    auth = FakeAuthenticator()
    cred = auth.register(
        challenge_b64=begin.json()["challenge"], rp_id="wt", origin="https://wt"
    )
    created_pk = await user_client.post(
        "/api/passkeys/finish", json={"label": "Key 1", "credential": cred}
    )
    assert created_pk.status_code == 201
    passkey_id = created_pk.json()["id"]

    # Advance past step-up window while keeping the session alive.
    await _age_session(user_client, clock)

    # Read endpoints and MCP token DELETE stay allowed without step-up.
    assert (await user_client.get("/api/passkeys")).status_code == 200
    assert (await user_client.get("/api/mcp-tokens")).status_code == 200

    # Sensitive mutations fail with 403 + X-WT-Reauth-Required: true.
    for response in (
        await user_client.post("/api/passkeys/begin", headers=ORIGIN_HEADERS),
        await user_client.post(
            "/api/passkeys/finish", json={"label": "Key 2", "credential": cred}
        ),
        await user_client.delete(f"/api/passkeys/{passkey_id}"),
        await user_client.post("/api/mcp-tokens", json={"label": "Second"}),
        await user_client.patch(
            f"/api/mcp-tokens/{token_id}", json={"allow_logs": True}
        ),
    ):
        assert response.status_code == 403
        assert response.headers.get(REAUTH_HEADER) == "true"

    # MCP token revocation works immediately without step-up.
    assert (await user_client.delete(f"/api/mcp-tokens/{token_id}")).status_code == 204

    # Wrong password/TOTP returns 403 (not 401) and does not unlock step-up.
    bad = await user_client.post(
        "/api/auth/reauth/password",
        json={"password": PASSWORD, "totp_code": _wrong_code(clock)},
    )
    assert bad.status_code == 403
    assert REAUTH_HEADER not in bad.headers

    # Valid password + TOTP unlocks step-up and transparently rehashes legacy Argon2id.
    ok = await user_client.post(
        "/api/auth/reauth/password",
        json={"password": PASSWORD, "totp_code": _code_now(clock)},
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["expires_at"] == (clock.now() + sessions.MAX_IDLE).isoformat().replace(
        "+00:00", "Z"
    )
    assert body["verified_until"] == (
        clock.now() + sessions.STEP_UP_WINDOW
    ).isoformat().replace("+00:00", "Z")

    with Session(ctx.engine) as session:
        upgraded = session.exec(select(Admin)).one().password_hash
    assert upgraded.startswith("$argon2id$v=19$m=65536,t=3,p=1$")

    # Sensitive mutations succeed again inside the new 5-minute window.
    assert (
        await user_client.post("/api/mcp-tokens", json={"label": "Second"})
    ).status_code == 201
    assert (await user_client.delete(f"/api/passkeys/{passkey_id}")).status_code == 204


@pytest.mark.anyio
async def test_step_up_via_passkey_uses_isolated_pool_and_handles_errors(
    clock: FakeClock, app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    _seed_admin(app)

    # No passkey saved yet -> begin returns 400.
    no_key = await user_client.post(
        "/api/auth/reauth/passkey/begin", headers=ORIGIN_HEADERS
    )
    assert no_key.status_code == 400

    # Register a passkey while freshly verified.
    reg_begin = await user_client.post("/api/passkeys/begin", headers=ORIGIN_HEADERS)
    auth = FakeAuthenticator(sign_count=1)
    reg_cred = auth.register(
        challenge_b64=reg_begin.json()["challenge"], rp_id="wt", origin="https://wt"
    )
    assert (
        await user_client.post(
            "/api/passkeys/finish", json={"label": "Pixel", "credential": reg_cred}
        )
    ).status_code == 201

    await _age_session(user_client, clock)

    # A login challenge cannot be spent on /reauth/passkey/finish (isolated pools).
    login_begin = await user_client.post(
        "/api/auth/passkey/begin", headers=ORIGIN_HEADERS
    )
    assert login_begin.status_code == 200
    cross_pool = await user_client.post(
        "/api/auth/reauth/passkey/finish",
        json=auth.authenticate(
            challenge_b64=login_begin.json()["challenge"],
            rp_id="wt",
            origin="https://wt",
        ),
    )
    assert cross_pool.status_code == 403

    # Unknown passkey returns 404.
    reauth_begin_404 = await user_client.post(
        "/api/auth/reauth/passkey/begin", headers=ORIGIN_HEADERS
    )
    assert reauth_begin_404.status_code == 200
    unknown = FakeAuthenticator()
    not_found = await user_client.post(
        "/api/auth/reauth/passkey/finish",
        json=unknown.authenticate(
            challenge_b64=reauth_begin_404.json()["challenge"],
            rp_id="wt",
            origin="https://wt",
        ),
    )
    assert not_found.status_code == 404

    # Wrong passwords do not block the passkey.
    for _ in range(5):
        ctx.login_limit.failure()
    assert ctx.login_limit.retry_after() is not None

    # Valid passkey assertion unlocks step-up and updates sign_count + last_used.
    reauth_begin = await user_client.post(
        "/api/auth/reauth/passkey/begin", headers=ORIGIN_HEADERS
    )
    assert reauth_begin.status_code == 200
    ok = await user_client.post(
        "/api/auth/reauth/passkey/finish",
        json=auth.authenticate(
            challenge_b64=reauth_begin.json()["challenge"],
            rp_id="wt",
            origin="https://wt",
        ),
    )
    assert ok.status_code == 200
    with Session(ctx.engine) as session:
        row = session.exec(select(Passkey)).one()
    assert row.sign_count > 1
    assert row.last_used == clock.now()

    assert (
        await user_client.post("/api/mcp-tokens", json={"label": "Unlocked"})
    ).status_code == 201


@pytest.mark.anyio
async def test_reauth_passkey_begin_without_admin_gives_409(
    user_client: httpx.AsyncClient,
) -> None:
    response = await user_client.post(
        "/api/auth/reauth/passkey/begin", headers=ORIGIN_HEADERS
    )
    assert response.status_code == 409


@pytest.mark.anyio
async def test_reauth_returns_401_if_session_revoked_mid_check(
    clock: FakeClock,
    app: FastAPI,
    user_client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_admin(app)

    def _revoked(_engine: object, _hash: str) -> None:
        return None

    monkeypatch.setattr(sessions, "verify_session", _revoked)

    response = await user_client.post(
        "/api/auth/reauth/password",
        json={"password": PASSWORD, "totp_code": _code_now(clock)},
    )
    assert response.status_code == 401

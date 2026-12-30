"""Tests for public passkey login routes on /api/auth."""

import httpx
import pytest
from fastapi import FastAPI
from sqlmodel import Session
from webauthn.helpers import bytes_to_base64url

from tests.webauthn_fake import FakeAuthenticator
from wt.auth import sessions
from wt.auth.password import hash_password
from wt.clock import FakeClock
from wt.context import AppContext
from wt.db.models import ADMIN_ID, Admin, Passkey

ORIGIN_HEADERS = {"Origin": "https://wt"}


def seed_admin(app: FastAPI) -> Admin:
    ctx: AppContext = app.state.ctx
    admin = Admin(
        id=ADMIN_ID,
        password_hash=hash_password("a long admin password"),
        totp_secret="JBSWY3DPEHPK3PXP",
        last_totp_step=0,
    )
    with Session(ctx.engine) as session:
        session.add(admin)
        session.commit()
        session.refresh(admin)
    return admin


def seed_passkey(
    app: FastAPI, clock: FakeClock, auth: FakeAuthenticator, rp_id: str = "wt"
) -> Passkey:
    ctx: AppContext = app.state.ctx
    row = Passkey(
        credential_id=auth.credential_id_b64,
        public_key=bytes_to_base64url(auth.cose_public_key_bytes()),
        sign_count=auth.sign_count,
        rp_id=rp_id,
        transports=["internal", "hybrid"],
        backed_up=True,
        label="Pixel 10 Pro",
        created=clock.now(),
    )
    with Session(ctx.engine) as session:
        session.add(row)
        session.commit()
        session.refresh(row)
    return row


@pytest.mark.anyio
async def test_passkey_login_sets_cookie_clears_failures_and_survives_revoke_sessions(
    app: FastAPI, client: httpx.AsyncClient, clock: FakeClock
) -> None:
    ctx: AppContext = app.state.ctx
    admin = seed_admin(app)
    auth = FakeAuthenticator()
    seed_passkey(app, clock, auth)

    # Record 2 failed attempts first; a good passkey login clears them.
    ctx.login_limit.failure()
    ctx.login_limit.failure()

    state = await client.get("/api/auth/state")
    assert state.json() == {
        "setup_required": False,
        "logged_in": False,
        "has_passkeys": True,
        "idle_timeout_seconds": 300,
        "expires_at": None,
    }
    # Different host with no passkeys reports has_passkeys=False.
    other_state = await client.get(
        "/api/auth/state", headers={"Host": "other.example.com"}
    )
    assert other_state.json()["has_passkeys"] is False

    begin = await client.post("/api/auth/passkey/begin", headers=ORIGIN_HEADERS)
    assert begin.status_code == 200
    options = begin.json()
    assert options["rpId"] == "wt"
    assert options["allowCredentials"] == []

    assertion = auth.authenticate(
        challenge_b64=options["challenge"],
        rp_id="wt",
        origin="https://wt",
        user_handle_b64=admin.passkey_user_id,
    )
    finish = await client.post("/api/auth/passkey/finish", json=assertion)
    assert finish.status_code == 200
    finish_body = finish.json()
    assert finish_body["setup_required"] is False
    assert finish_body["logged_in"] is True
    assert finish_body["has_passkeys"] is True
    assert finish_body["idle_timeout_seconds"] == 300
    assert finish_body["expires_at"] is not None
    tab_token = finish_body["tab_token"]
    assert len(tab_token) >= 43
    assert any(
        c.startswith("wt_browser=") and "Max-Age" not in c
        for c in finish.headers.get_list("set-cookie")
    )
    assert (
        await client.get(
            "/api/auth/state", headers={"Authorization": f"Bearer {tab_token}"}
        )
    ).json()["logged_in"] is True

    # Revoking sessions logs out the tab, while passkey login keeps working.
    sessions.delete_all_sessions(ctx.engine)
    assert (
        await client.get(
            "/api/auth/state", headers={"Authorization": f"Bearer {tab_token}"}
        )
    ).json()["logged_in"] is False

    begin_2 = await client.post("/api/auth/passkey/begin", headers=ORIGIN_HEADERS)
    assertion_2 = auth.authenticate(
        challenge_b64=begin_2.json()["challenge"],
        rp_id="wt",
        origin="https://wt",
    )
    assert (
        await client.post("/api/auth/passkey/finish", json=assertion_2)
    ).status_code == 200


@pytest.mark.anyio
async def test_passkey_login_errors(
    app: FastAPI, client: httpx.AsyncClient, clock: FakeClock
) -> None:
    ctx: AppContext = app.state.ctx
    auth = FakeAuthenticator()

    # Before admin setup -> 409 on both begin and finish.
    assert (
        await client.post("/api/auth/passkey/begin", headers=ORIGIN_HEADERS)
    ).status_code == 409
    assert (
        await client.post(
            "/api/auth/passkey/finish",
            json=auth.authenticate(
                challenge_b64=bytes_to_base64url(b"x" * 32),
                rp_id="wt",
                origin="https://wt",
            ),
        )
    ).status_code == 409

    seed_admin(app)

    # Admin exists, 0 passkeys -> 400 on begin.
    assert (
        await client.post("/api/auth/passkey/begin", headers=ORIGIN_HEADERS)
    ).status_code == 400

    seed_passkey(app, clock, auth)

    # IP Host/Origin -> 400 from webauthn_origin; cross-origin -> 403 from CSRF guard.
    assert (
        await client.post(
            "/api/auth/passkey/begin",
            headers={"Host": "192.168.1.50", "Origin": "https://192.168.1.50"},
        )
    ).status_code == 400
    assert (
        await client.post(
            "/api/auth/passkey/begin", headers={"Origin": "https://evil.example.com"}
        )
    ).status_code == 403

    # Concurrent auth check -> 429 on finish.
    begin_ok = await client.post("/api/auth/passkey/begin", headers=ORIGIN_HEADERS)
    valid_assertion = auth.authenticate(
        challenge_b64=begin_ok.json()["challenge"],
        rp_id="wt",
        origin="https://wt",
    )
    with ctx.login_limit.attempt() as acquired:
        assert acquired is True
        concurrent = await client.post("/api/auth/passkey/finish", json=valid_assertion)
    assert concurrent.status_code == 429

    # Unknown credential returns 404 (so client can call signalUnknownCredential).
    stranger = FakeAuthenticator()
    begin_404 = await client.post("/api/auth/passkey/begin", headers=ORIGIN_HEADERS)
    res_404 = await client.post(
        "/api/auth/passkey/finish",
        json=stranger.authenticate(
            challenge_b64=begin_404.json()["challenge"],
            rp_id="wt",
            origin="https://wt",
        ),
    )
    assert res_404.status_code == 404

    # Bad passkeys do not block the password login.
    for _ in range(5):
        bad = await client.post(
            "/api/auth/passkey/finish",
            json=auth.authenticate(
                challenge_b64=bytes_to_base64url(b"y" * 32),
                rp_id="wt",
                origin="https://wt",
            ),
        )
        assert bad.status_code == 401

    assert ctx.login_limit.retry_after() is None


@pytest.mark.anyio
async def test_passkey_login_begin_is_rate_limited(
    app: FastAPI, client: httpx.AsyncClient, clock: FakeClock
) -> None:
    seed_admin(app)
    auth = FakeAuthenticator()
    seed_passkey(app, clock, auth)

    for _ in range(15):
        res = await client.post("/api/auth/passkey/begin", headers=ORIGIN_HEADERS)
        assert res.status_code == 200

    blocked = await client.post("/api/auth/passkey/begin", headers=ORIGIN_HEADERS)
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1

    clock.advance(60)
    recovered = await client.post("/api/auth/passkey/begin", headers=ORIGIN_HEADERS)
    assert recovered.status_code == 200


@pytest.mark.anyio
async def test_wrong_passwords_do_not_block_the_passkey_login(
    app: FastAPI, client: httpx.AsyncClient, clock: FakeClock
) -> None:
    """Else each stranger can keep the admin out."""
    seed_admin(app)
    auth = FakeAuthenticator()
    seed_passkey(app, clock, auth)
    ctx: AppContext = app.state.ctx
    for _ in range(5):
        ctx.login_limit.failure()
    login = {"password": "a long admin password", "totp_code": "000000"}
    assert (await client.post("/api/auth/login", json=login)).status_code == 429

    begin = await client.post("/api/auth/passkey/begin", headers=ORIGIN_HEADERS)
    assert begin.status_code == 200
    finish = await client.post(
        "/api/auth/passkey/finish",
        json=auth.authenticate(
            challenge_b64=begin.json()["challenge"], rp_id="wt", origin="https://wt"
        ),
    )
    assert finish.status_code == 200

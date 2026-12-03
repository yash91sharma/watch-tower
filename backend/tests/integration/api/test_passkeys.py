"""Tests for protected passkey management routes on /api/passkeys."""

import httpx
import pytest
from fastapi import FastAPI
from sqlmodel import Session
from webauthn.helpers import bytes_to_base64url

from tests.webauthn_fake import FakeAuthenticator
from wt.auth.passkeys import MAX_PASSKEYS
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


@pytest.mark.anyio
async def test_passkey_routes_require_session_and_admin(
    app: FastAPI, client: httpx.AsyncClient, user_client: httpx.AsyncClient
) -> None:
    assert (await client.get("/api/passkeys")).status_code == 401
    assert (await client.post("/api/passkeys/begin")).status_code == 401
    assert (await client.delete("/api/passkeys/1")).status_code == 401

    # Logged-in cookie with no Admin row -> 409.
    assert (await user_client.get("/api/passkeys")).status_code == 409
    assert (
        await user_client.post("/api/passkeys/begin", headers=ORIGIN_HEADERS)
    ).status_code == 409


@pytest.mark.anyio
async def test_register_list_ip_host_duplicate_limit_and_delete(
    app: FastAPI, user_client: httpx.AsyncClient, clock: FakeClock
) -> None:
    ctx: AppContext = app.state.ctx
    admin = seed_admin(app)
    auth = FakeAuthenticator(backed_up=True)

    # Initial list on domain vs IP host.
    empty = await user_client.get("/api/passkeys")
    assert empty.status_code == 200
    assert empty.json() == {
        "rp_id": "wt",
        "user_id": admin.passkey_user_id,
        "passkeys": [],
    }

    ip_state = await user_client.get("/api/passkeys", headers={"Host": "192.168.1.50"})
    assert ip_state.status_code == 200
    assert ip_state.json()["rp_id"] is None

    # Bad Origin on begin -> 400.
    bad_begin = await user_client.post(
        "/api/passkeys/begin",
        headers={"Host": "192.168.1.50", "Origin": "https://192.168.1.50"},
    )
    assert bad_begin.status_code == 400

    # Valid registration ceremony.
    begin = await user_client.post("/api/passkeys/begin", headers=ORIGIN_HEADERS)
    assert begin.status_code == 200
    options = begin.json()
    assert options["rp"] == {"id": "wt", "name": "Watch Tower"}
    assert options["user"]["id"] == admin.passkey_user_id

    cred = auth.register(
        challenge_b64=options["challenge"],
        rp_id="wt",
        origin="https://wt",
        transports=["internal", "hybrid"],
    )
    created = await user_client.post(
        "/api/passkeys/finish",
        json={"label": "  Pixel 10 Pro  ", "credential": cred},
    )
    assert created.status_code == 201
    item = created.json()
    assert item["label"] == "Pixel 10 Pro"
    assert item["credential_id"] == auth.credential_id_b64
    assert item["rp_id"] == "wt"
    assert item["backed_up"] is True
    assert item["last_used"] is None
    assert "public_key" not in item

    # Re-using burned challenge fails with 400.
    replay = await user_client.post(
        "/api/passkeys/finish",
        json={"label": "Pixel", "credential": cred},
    )
    assert replay.status_code == 400

    # Registering same credential_id again -> 409.
    begin_dup = await user_client.post("/api/passkeys/begin", headers=ORIGIN_HEADERS)
    assert begin_dup.json()["excludeCredentials"] == [
        {
            "id": auth.credential_id_b64,
            "type": "public-key",
            "transports": ["internal", "hybrid"],
        }
    ]
    dup = await user_client.post(
        "/api/passkeys/finish",
        json={
            "label": "Pixel 2",
            "credential": auth.register(
                challenge_b64=begin_dup.json()["challenge"],
                rp_id="wt",
                origin="https://wt",
            ),
        },
    )
    assert dup.status_code == 409

    # List returns the saved passkey.
    listed = await user_client.get("/api/passkeys")
    assert len(listed.json()["passkeys"]) == 1

    # Fill to MAX_PASSKEYS - 1 more -> begin and finish enforce 409 limit.
    begin_before_full = await user_client.post(
        "/api/passkeys/begin", headers=ORIGIN_HEADERS
    )
    assert begin_before_full.status_code == 200
    with Session(ctx.engine) as session:
        for index in range(MAX_PASSKEYS - 1):
            session.add(
                Passkey(
                    credential_id=bytes_to_base64url(f"extra-{index:04d}".encode()),
                    public_key="cHVibGljLWtleQ",
                    sign_count=0,
                    rp_id="wt",
                    transports=[],
                    backed_up=False,
                    label=f"Key {index}",
                    created=clock.now(),
                )
            )
        session.commit()

    other_auth = FakeAuthenticator()
    full_finish = await user_client.post(
        "/api/passkeys/finish",
        json={
            "label": "Overflow",
            "credential": other_auth.register(
                challenge_b64=begin_before_full.json()["challenge"],
                rp_id="wt",
                origin="https://wt",
            ),
        },
    )
    assert full_finish.status_code == 409
    assert (
        await user_client.post("/api/passkeys/begin", headers=ORIGIN_HEADERS)
    ).status_code == 409

    # Delete returns 204 once, then 404.
    assert (await user_client.delete(f"/api/passkeys/{item['id']}")).status_code == 204
    assert (await user_client.delete(f"/api/passkeys/{item['id']}")).status_code == 404

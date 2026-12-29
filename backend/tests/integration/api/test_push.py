"""Tests for /api/push: VAPID key, device subscriptions, test push and script push."""

import json
from dataclasses import replace

import httpx
import pytest
import respx
from fakes.push.crypto import decrypt_aes128gcm, make_subscriber
from fastapi import FastAPI
from pydantic import SecretStr

from wt.auth import sessions
from wt.clock import FakeClock
from wt.context import AppContext
from wt.notify.push import MAX_SUBSCRIPTIONS, endpoint_hash, get_or_create_vapid
from wt.notify.queue import PushQueue

pytestmark = pytest.mark.anyio

PUSH_URL = "http://push.test:8000"
ENDPOINT = f"{PUSH_URL}/sub/1"
PUSH_TOKEN = "my-script-push-token"


@pytest.fixture(autouse=True)
def allow_test_push(app: FastAPI) -> None:
    ctx: AppContext = app.state.ctx
    env = ctx.env.model_copy(
        update={
            "push_test_url": PUSH_URL,
            "push_token": SecretStr(PUSH_TOKEN),
        }
    )
    app.state.ctx = replace(ctx, env=env, push_queue=PushQueue(ctx.engine, env))


def sub_body(
    endpoint: str = ENDPOINT,
    label: str = "Pixel 10 Pro",
    p256dh: str | None = None,
    auth: str | None = None,
) -> dict[str, object]:
    _, default_pub, default_auth = make_subscriber()
    return {
        "endpoint": endpoint,
        "keys": {
            "p256dh": p256dh if p256dh is not None else default_pub,
            "auth": auth if auth is not None else default_auth,
        },
        "label": label,
    }


async def test_get_push_returns_vapid_public_key_and_empty_list(
    user_client: httpx.AsyncClient,
) -> None:
    first = await user_client.get("/api/push")
    second = await user_client.get("/api/push")

    assert first.status_code == 200
    body = first.json()
    assert len(body["vapid_public_key"]) >= 80
    assert body["subscriptions"] == []
    assert second.json()["vapid_public_key"] == body["vapid_public_key"]


async def test_get_push_with_wrong_secret_key_returns_500(
    app: FastAPI, user_client: httpx.AsyncClient
) -> None:
    ctx: AppContext = app.state.ctx
    get_or_create_vapid(ctx.engine, SecretStr("right-key"))
    app.state.ctx = replace(
        ctx, env=ctx.env.model_copy(update={"secret_key": SecretStr("wrong-key")})
    )

    response = await user_client.get("/api/push")

    assert response.status_code == 500
    assert "WT_SECRET_KEY" in response.json()["detail"]


async def test_subscribe_list_upsert_and_delete(
    user_client: httpx.AsyncClient,
) -> None:
    created = await user_client.post(
        "/api/push/subscriptions", json=sub_body(label="  Pixel 10 Pro  ")
    )
    assert created.status_code == 201
    item = created.json()
    assert item["label"] == "Pixel 10 Pro"
    assert item["endpoint_hash"] == endpoint_hash(ENDPOINT)
    assert "endpoint" not in item
    assert "keys" not in item

    # Re-subscribing the same endpoint updates the existing row.
    updated = await user_client.post(
        "/api/push/subscriptions", json=sub_body(label="Pixel Work")
    )
    assert updated.status_code == 201
    assert updated.json()["id"] == item["id"]
    assert updated.json()["label"] == "Pixel Work"

    listed = (await user_client.get("/api/push")).json()["subscriptions"]
    assert len(listed) == 1
    assert listed[0]["label"] == "Pixel Work"

    deleted = await user_client.delete(f"/api/push/subscriptions/{item['id']}")
    assert deleted.status_code == 204
    assert (await user_client.get("/api/push")).json()["subscriptions"] == []

    missing = await user_client.delete(f"/api/push/subscriptions/{item['id']}")
    assert missing.status_code == 404
    assert (await user_client.delete("/api/push/subscriptions/0")).status_code == 422
    assert (
        await user_client.delete(
            "/api/push/subscriptions/99999999999999999999999999999"
        )
    ).status_code == 422


async def test_subscribe_validation_and_limit(
    user_client: httpx.AsyncClient,
) -> None:
    bad_endpoint = await user_client.post(
        "/api/push/subscriptions",
        json=sub_body(endpoint="https://evil.example.com/push"),
    )
    assert bad_endpoint.status_code == 400

    bad_keys = await user_client.post(
        "/api/push/subscriptions",
        json=sub_body(p256dh="bad", auth="bad", label=""),
    )
    assert bad_keys.status_code == 422

    for index in range(MAX_SUBSCRIPTIONS):
        res = await user_client.post(
            "/api/push/subscriptions",
            json=sub_body(endpoint=f"{PUSH_URL}/sub/{index}", label=f"Dev {index}"),
        )
        assert res.status_code == 201

    over_limit = await user_client.post(
        "/api/push/subscriptions",
        json=sub_body(endpoint=f"{PUSH_URL}/sub/extra", label="Extra"),
    )
    assert over_limit.status_code == 409


async def test_push_test_button_flow(
    user_client: httpx.AsyncClient, clock: FakeClock
) -> None:
    no_subs = await user_client.post("/api/push/test")
    assert no_subs.status_code == 400

    priv, pub, auth = make_subscriber()
    await user_client.post(
        "/api/push/subscriptions",
        json=sub_body(p256dh=pub, auth=auth),
    )

    with respx.mock:
        route = respx.post(ENDPOINT).mock(return_value=httpx.Response(201))
        ok = await user_client.post("/api/push/test")

    assert ok.status_code == 204
    payload = json.loads(
        decrypt_aes128gcm(route.calls.last.request.content, priv, auth)
    )
    assert payload == {
        "title": "WT test notification",
        "body": "Web Push works. WT can send notifications.",
        "path": "/settings",
        "timestamp": 1_767_225_600_000,
    }

    with respx.mock:
        respx.post(ENDPOINT).mock(return_value=httpx.Response(500))
        failed = await user_client.post("/api/push/test")

    assert failed.status_code == 502
    # The test push does not wait for a retry.
    (device,) = (await user_client.get("/api/push")).json()["subscriptions"]
    assert device["delivery_status"] == "Last push failed"


async def test_script_push_send_auth_validation_and_delivery(
    app: FastAPI, client: httpx.AsyncClient, user_client: httpx.AsyncClient
) -> None:
    headers = {"Authorization": f"Bearer {PUSH_TOKEN}"}
    good_payload = {
        "title": "Backup failed",
        "body": "restic exit 1",
        "priority": "high",
        "path": "/apps",
    }

    # `client` must stay unauthenticated even when `user_client` is in the same test.
    assert sessions.BROWSER_COOKIE not in client.cookies

    # Missing, non-bearer, wrong or non-ASCII bearer token -> 401 (no session cookie required).
    assert (await client.post("/api/push/send", json=good_payload)).status_code == 401
    assert (
        await client.post(
            "/api/push/send",
            json=good_payload,
            headers={"Authorization": "Basic abc"},
        )
    ).status_code == 401
    assert (
        await client.post(
            "/api/push/send",
            json=good_payload,
            headers={"Authorization": "Bearer wrong"},
        )
    ).status_code == 401
    assert (
        await client.post(
            "/api/push/send",
            json=good_payload,
            headers=httpx.Headers([(b"authorization", b"Bearer caf\xe9")]),
        )
    ).status_code == 401

    # Valid token, 0 subscriptions -> 409.
    assert (
        await client.post("/api/push/send", json=good_payload, headers=headers)
    ).status_code == 409

    # Bad path, non-string or empty title -> 422.
    for bad in (
        {**good_payload, "title": "   "},
        {**good_payload, "title": 123},
        {**good_payload, "path": "https://evil.example"},
        {**good_payload, "path": "//evil.example"},
        {**good_payload, "path": "/bad path"},
    ):
        assert (
            await client.post("/api/push/send", json=bad, headers=headers)
        ).status_code == 422

    # Subscribe a device, then send via script token (using unauthenticated `client`).
    priv, pub, auth = make_subscriber()
    await user_client.post(
        "/api/push/subscriptions",
        json=sub_body(p256dh=pub, auth=auth),
    )

    with respx.mock:
        route = respx.post(ENDPOINT).mock(return_value=httpx.Response(201))
        sent = await client.post("/api/push/send", json=good_payload, headers=headers)

    assert sent.status_code == 204
    request = route.calls.last.request
    assert request.headers["Urgency"] == "high"
    payload = json.loads(decrypt_aes128gcm(request.content, priv, auth))
    del payload["timestamp"]
    assert payload == {
        "title": "Backup failed",
        "body": "restic exit 1",
        "path": "/apps",
    }

    with respx.mock:
        respx.post(ENDPOINT).mock(return_value=httpx.Response(403))
        failed = await client.post("/api/push/send", json=good_payload, headers=headers)

    assert failed.status_code == 502

    # A temporary fault -> 202: WT tries again later.
    with respx.mock:
        respx.post(ENDPOINT).mock(return_value=httpx.Response(500))
        queued = await client.post("/api/push/send", json=good_payload, headers=headers)

    assert queued.status_code == 202
    (device,) = (await user_client.get("/api/push")).json()["subscriptions"]
    assert device["delivery_status"] == "1 waiting"

    # When WT_PUSH_TOKEN is not configured, any token gives 401.
    ctx: AppContext = app.state.ctx
    app.state.ctx = replace(ctx, env=ctx.env.model_copy(update={"push_token": None}))
    assert (
        await client.post("/api/push/send", json=good_payload, headers=headers)
    ).status_code == 401


async def test_script_push_send_rate_limits_failed_tokens(
    client: httpx.AsyncClient,
) -> None:
    payload = {"title": "Hi", "body": "Body"}
    bad_headers = {"Authorization": "Bearer wrong"}
    good_headers = {"Authorization": f"Bearer {PUSH_TOKEN}"}

    for _ in range(5):
        res = await client.post("/api/push/send", json=payload, headers=bad_headers)
        assert res.status_code == 401

    blocked = await client.post("/api/push/send", json=payload, headers=good_headers)
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1


async def test_wrong_push_tokens_do_not_block_a_long_correct_token(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    """Nobody can guess a long token. A short one stays blocked (the test above)."""
    token = "t" * 32
    ctx: AppContext = app.state.ctx
    env = ctx.env.model_copy(update={"push_token": SecretStr(token)})
    app.state.ctx = replace(ctx, env=env)

    async def send(value: str) -> int:
        response = await client.post(
            "/api/push/send",
            json={"title": "Hi", "body": "Body"},
            headers={"Authorization": f"Bearer {value}"},
        )
        return response.status_code

    assert [await send("wrong") for _ in range(6)] == [401] * 5 + [429]
    # 409: the token is correct, but there is no device.
    assert await send(token) == 409


@pytest.mark.parametrize(
    ("header", "status"),
    [
        (f"bearer {PUSH_TOKEN}", 409),
        (f"  BEARER   {PUSH_TOKEN}  ", 409),
        (f"Bearer {PUSH_TOKEN} extra", 401),
        ("Bearer", 401),
    ],
)
async def test_script_push_send_parses_bearer_like_the_session(
    client: httpx.AsyncClient, header: str, status: int
) -> None:
    """The scheme name has no case and spaces around the token do not matter.

    The token is correct, but there are no subscriptions: 409 shows that auth passed.
    """
    response = await client.post(
        "/api/push/send",
        json={"title": "t", "body": "b"},
        headers={"Authorization": header},
    )

    assert response.status_code == status

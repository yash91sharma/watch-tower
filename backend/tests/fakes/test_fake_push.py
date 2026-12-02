"""The fake Web Push relay of the E2E stack (e2e/fakes/push)."""

import json

import httpx
import pytest
from fakes.push.app import create_app

from wt.notify.webpush import encrypt_payload, generate_vapid_keys, vapid_auth_header

pytestmark = pytest.mark.anyio

BASE_URL = "http://push:8000"


def client() -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=create_app(BASE_URL))
    return httpx.AsyncClient(transport=transport, base_url=BASE_URL)


async def test_subscribe_verify_vapid_and_decrypt_message() -> None:
    vapid = generate_vapid_keys()
    async with client() as http:
        sub = (await http.post("/_control/subscriptions/ch1")).json()
        endpoint = sub["endpoint"]
        assert endpoint == f"{BASE_URL}/push/ch1"

        payload = json.dumps(
            {"title": "Update: web", "body": "1.0 -> 1.2", "path": "/containers/web"}
        ).encode()
        body = encrypt_payload(payload, sub["keys"]["p256dh"], sub["keys"]["auth"])
        auth_header = vapid_auth_header(vapid, endpoint, now_epoch=1_700_000_000)

        res = await http.post(
            "/push/ch1",
            content=body,
            headers={
                "Authorization": auth_header,
                "Content-Encoding": "aes128gcm",
                "Content-Type": "application/octet-stream",
                "TTL": "86400",
                "Urgency": "high",
            },
        )
        assert res.status_code == 201

        messages = (await http.get("/_control/messages/ch1")).json()
        assert messages == [
            {
                "title": "Update: web",
                "body": "1.0 -> 1.2",
                "path": "/containers/web",
                "urgency": "high",
                "vapid_public_key": vapid.public_key,
            }
        ]


async def test_modes_unknown_channel_bad_vapid_and_reset() -> None:
    async with client() as http:
        sub = (await http.post("/_control/subscriptions/ch1")).json()
        body = encrypt_payload(b"{}", sub["keys"]["p256dh"], sub["keys"]["auth"])
        vapid = generate_vapid_keys()
        headers = {
            "Authorization": vapid_auth_header(vapid, sub["endpoint"], 1_700_000_000),
            "Content-Encoding": "aes128gcm",
            "Urgency": "normal",
        }

        assert (
            await http.post("/push/unknown", content=body, headers=headers)
        ).status_code == 404
        assert (
            await http.post(
                "/push/ch1",
                content=body,
                headers={**headers, "Authorization": "Bearer wrong"},
            )
        ).status_code == 401

        await http.put("/_control/mode", json={"mode": "gone"})
        assert (
            await http.post("/push/ch1", content=body, headers=headers)
        ).status_code == 410

        await http.put("/_control/mode", json={"mode": "error"})
        assert (
            await http.post("/push/ch1", content=body, headers=headers)
        ).status_code == 500

        await http.post("/_control/reset")
        assert (
            await http.post("/push/ch1", content=body, headers=headers)
        ).status_code == 201
        await http.post("/_control/reset")
        assert (await http.get("/_control/messages/ch1")).json() == []

"""Fake RFC 8030 / RFC 8291 / RFC 8292 Web Push relay for the E2E stack.

Verifies ES256 VAPID JWT headers and decrypts real `aes128gcm` payloads.
Control routes under `/_control` manage test channels, modes and received messages.
Run: uvicorn fakes.push.app:app
"""

import json
import os
from typing import Annotated, Any, Literal

from cryptography.exceptions import InvalidTag
from fakes.push.crypto import (
    SubscriberKeys,
    decrypt_aes128gcm,
    make_subscriber_keys,
    verify_vapid,
)
from fastapi import Body, FastAPI, Header, Request, Response
from fastapi.responses import JSONResponse

Mode = Literal["good", "gone", "error"]


def create_app(base_url: str = "http://push:8000") -> FastAPI:
    app = FastAPI(title="Fake Web Push")
    mode: Mode = "good"
    channels: dict[str, SubscriberKeys] = {}
    messages: dict[str, list[dict[str, Any]]] = {}

    @app.post("/_control/subscriptions/{channel}")
    def create_channel(channel: str) -> dict[str, Any]:
        keys = make_subscriber_keys()
        channels[channel] = keys
        messages.setdefault(channel, [])
        return {
            "endpoint": f"{base_url}/push/{channel}",
            "keys": {"p256dh": keys.p256dh, "auth": keys.auth},
        }

    @app.post("/push/{channel}", status_code=201)
    async def receive_push(
        channel: str,
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
        content_encoding: Annotated[str | None, Header()] = None,
        urgency: Annotated[str | None, Header()] = None,
    ) -> Response:
        if mode == "error":
            return JSONResponse({"error": "Fake push relay error"}, status_code=500)
        if mode == "gone":
            return JSONResponse({"error": "Subscription expired"}, status_code=410)
        keys = channels.get(channel)
        if keys is None:
            return JSONResponse({"error": "Unknown channel"}, status_code=404)
        vapid_pub = verify_vapid(authorization, base_url)
        if vapid_pub is None or content_encoding != "aes128gcm":
            return JSONResponse({"error": "Invalid VAPID or encoding"}, status_code=401)
        body = await request.body()
        try:
            plaintext = decrypt_aes128gcm(body, keys.private_key, keys.auth_bytes)
            payload: dict[str, Any] = json.loads(plaintext.decode("utf-8"))
        except InvalidTag, ValueError:
            return JSONResponse({"error": "Decryption failed"}, status_code=400)
        messages.setdefault(channel, []).append(
            {
                "title": payload.get("title"),
                "body": payload.get("body"),
                "path": payload.get("path"),
                "urgency": urgency,
                "vapid_public_key": vapid_pub,
            }
        )
        return Response(status_code=201)

    @app.get("/_control/messages/{channel}")
    def get_messages(channel: str) -> list[dict[str, Any]]:
        return list(messages.get(channel, []))

    @app.put("/_control/mode", status_code=204)
    def set_mode(new_mode: Annotated[Mode, Body(embed=True, alias="mode")]) -> None:
        nonlocal mode
        mode = new_mode

    @app.post("/_control/reset", status_code=204)
    def reset() -> None:
        nonlocal mode
        mode = "good"
        for items in messages.values():
            items.clear()

    return app


app = create_app(os.environ.get("FAKE_PUSH_BASE_URL", "http://push:8000"))

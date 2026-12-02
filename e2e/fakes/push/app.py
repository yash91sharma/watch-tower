"""Fake RFC 8030 / RFC 8291 / RFC 8292 Web Push relay for the E2E stack.

Verifies ES256 VAPID JWT headers and decrypts real `aes128gcm` payloads.
Control routes under `/_control` manage test channels, modes and received messages.
Run: uvicorn fakes.push.app:app
"""

import json
import os
import struct
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import Body, FastAPI, Header, Request, Response
from fastapi.responses import JSONResponse

from wt.notify.webpush import VAPID_SUBJECT, WebPushError, b64url_decode, b64url_encode

Mode = Literal["good", "gone", "error"]


@dataclass(frozen=True)
class _ChannelKeys:
    private_key: ec.EllipticCurvePrivateKey
    public_bytes: bytes
    auth_bytes: bytes


def _verify_vapid(authorization: str | None, expected_aud: str) -> str | None:
    if authorization is None or not authorization.startswith("vapid t="):
        return None
    token, sep, pub_b64 = authorization.removeprefix("vapid t=").partition(", k=")
    if not sep or token.count(".") != 2:
        return None
    head_b64, claims_b64, sig_b64 = token.split(".")
    try:
        header = json.loads(b64url_decode(head_b64))
        claims = json.loads(b64url_decode(claims_b64))
        sig = b64url_decode(sig_b64)
        pub_bytes = b64url_decode(pub_b64)
        if (
            header.get("alg") != "ES256"
            or claims.get("aud") != expected_aud
            or claims.get("sub") != VAPID_SUBJECT
            or len(sig) != 64
            or len(pub_bytes) != 65
        ):
            return None
        r = int.from_bytes(sig[:32], "big")
        s = int.from_bytes(sig[32:], "big")
        public_key = ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), pub_bytes
        )
        public_key.verify(
            encode_dss_signature(r, s),
            f"{head_b64}.{claims_b64}".encode("ascii"),
            ec.ECDSA(hashes.SHA256()),
        )
    except WebPushError, ValueError, InvalidSignature:
        return None
    return pub_b64


def _decrypt_aes128gcm(body: bytes, channel: _ChannelKeys) -> dict[str, Any]:
    if len(body) < 86:
        raise ValueError("Payload too short")
    salt = body[:16]
    (rs,) = struct.unpack(">I", body[16:20])
    idlen = body[20]
    if rs < 18 or idlen != 65 or len(body) < 21 + idlen + 17:
        raise ValueError("Invalid aes128gcm header")
    as_public_bytes = body[21 : 21 + idlen]
    ciphertext = body[21 + idlen :]

    as_public = ec.EllipticCurvePublicKey.from_encoded_point(
        ec.SECP256R1(), as_public_bytes
    )
    shared = channel.private_key.exchange(ec.ECDH(), as_public)
    ikm = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=channel.auth_bytes,
        info=b"WebPush: info\x00" + channel.public_bytes + as_public_bytes,
    ).derive(shared)
    cek = HKDF(
        algorithm=hashes.SHA256(),
        length=16,
        salt=salt,
        info=b"Content-Encoding: aes128gcm\x00",
    ).derive(ikm)
    nonce = HKDF(
        algorithm=hashes.SHA256(),
        length=12,
        salt=salt,
        info=b"Content-Encoding: nonce\x00",
    ).derive(ikm)
    padded = AESGCM(cek).decrypt(nonce, ciphertext, None)
    if not padded.endswith(b"\x02"):
        raise ValueError("Missing record delimiter")
    parsed: dict[str, Any] = json.loads(padded[:-1].decode("utf-8"))
    return parsed


def create_app(base_url: str = "http://push:8000") -> FastAPI:
    app = FastAPI(title="Fake Web Push")
    mode: Mode = "good"
    channels: dict[str, _ChannelKeys] = {}
    messages: dict[str, list[dict[str, Any]]] = {}

    @app.post("/_control/subscriptions/{channel}")
    def create_channel(channel: str) -> dict[str, Any]:
        private_key = ec.generate_private_key(ec.SECP256R1())
        public_bytes = private_key.public_key().public_bytes(
            Encoding.X962, PublicFormat.UncompressedPoint
        )
        auth_bytes = os.urandom(16)
        channels[channel] = _ChannelKeys(private_key, public_bytes, auth_bytes)
        messages.setdefault(channel, [])
        return {
            "endpoint": f"{base_url}/push/{channel}",
            "keys": {
                "p256dh": b64url_encode(public_bytes),
                "auth": b64url_encode(auth_bytes),
            },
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
        vapid_pub = _verify_vapid(authorization, base_url)
        if vapid_pub is None or content_encoding != "aes128gcm":
            return JSONResponse({"error": "Invalid VAPID or encoding"}, status_code=401)
        body = await request.body()
        try:
            payload = _decrypt_aes128gcm(body, keys)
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

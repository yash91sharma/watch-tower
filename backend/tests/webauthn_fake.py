"""Software WebAuthn authenticator for unit and integration tests."""

import hashlib
import json
import os
import struct
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url, encode_cbor

FLAG_UP = 0x01
FLAG_UV = 0x04
FLAG_BE = 0x08
FLAG_BS = 0x10
FLAG_AT = 0x40


class FakeAuthenticator:
    """Creates real P-256 WebAuthn registration and assertion JSON payloads."""

    def __init__(
        self,
        *,
        credential_id: bytes | None = None,
        aaguid: bytes = b"\x00" * 16,
        backed_up: bool = True,
        sign_count: int = 0,
    ) -> None:
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = credential_id or os.urandom(16)
        self.aaguid = aaguid
        self.backed_up = backed_up
        self.sign_count = sign_count

    @property
    def credential_id_b64(self) -> str:
        return bytes_to_base64url(self.credential_id)

    def cose_public_key_bytes(self) -> bytes:
        numbers = self.private_key.public_key().public_numbers()
        x_bytes = numbers.x.to_bytes(32, "big")
        y_bytes = numbers.y.to_bytes(32, "big")
        # COSE_Key: kty=EC2(2), alg=ES256(-7), crv=P-256(1), x(-2), y(-3).
        return encode_cbor({1: 2, 3: -7, -1: 1, -2: x_bytes, -3: y_bytes})

    def register(
        self,
        *,
        challenge_b64: str,
        rp_id: str,
        origin: str,
        uv: bool = True,
        up: bool = True,
        transports: list[str] | None = None,
        client_type: str = "webauthn.create",
    ) -> dict[str, Any]:
        flags = FLAG_AT
        if up:
            flags |= FLAG_UP
        if uv:
            flags |= FLAG_UV
        if self.backed_up:
            flags |= FLAG_BE | FLAG_BS

        rp_id_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
        header = rp_id_hash + struct.pack(">BI", flags, self.sign_count)
        attested = (
            self.aaguid
            + struct.pack(">H", len(self.credential_id))
            + self.credential_id
            + self.cose_public_key_bytes()
        )
        auth_data = header + attested
        attestation_object = encode_cbor(
            {"fmt": "none", "attStmt": {}, "authData": auth_data}
        )
        client_data = json.dumps(
            {
                "type": client_type,
                "challenge": challenge_b64,
                "origin": origin,
                "crossOrigin": False,
            }
        ).encode("utf-8")

        response: dict[str, Any] = {
            "clientDataJSON": bytes_to_base64url(client_data),
            "attestationObject": bytes_to_base64url(attestation_object),
        }
        if transports is not None:
            response["transports"] = transports
        return {
            "id": self.credential_id_b64,
            "rawId": self.credential_id_b64,
            "type": "public-key",
            "response": response,
        }

    def authenticate(
        self,
        *,
        challenge_b64: str,
        rp_id: str,
        origin: str,
        user_handle_b64: str | None = None,
        uv: bool = True,
        up: bool = True,
        sign_count: int | None = None,
        client_type: str = "webauthn.get",
    ) -> dict[str, Any]:
        flags = 0
        if up:
            flags |= FLAG_UP
        if uv:
            flags |= FLAG_UV
        if self.backed_up:
            flags |= FLAG_BE | FLAG_BS

        if sign_count is not None:
            counter = sign_count
        elif self.sign_count > 0:
            self.sign_count += 1
            counter = self.sign_count
        else:
            counter = 0

        rp_id_hash = hashlib.sha256(rp_id.encode("utf-8")).digest()
        auth_data = rp_id_hash + struct.pack(">BI", flags, counter)
        client_data = json.dumps(
            {
                "type": client_type,
                "challenge": challenge_b64,
                "origin": origin,
                "crossOrigin": False,
            }
        ).encode("utf-8")
        client_data_hash = hashlib.sha256(client_data).digest()
        signature = self.private_key.sign(
            auth_data + client_data_hash, ec.ECDSA(hashes.SHA256())
        )

        response: dict[str, Any] = {
            "clientDataJSON": bytes_to_base64url(client_data),
            "authenticatorData": bytes_to_base64url(auth_data),
            "signature": bytes_to_base64url(signature),
        }
        if user_handle_b64 is not None:
            # Round-trip check that test callers pass valid base64url.
            _ = base64url_to_bytes(user_handle_b64)
            response["userHandle"] = user_handle_b64
        return {
            "id": self.credential_id_b64,
            "rawId": self.credential_id_b64,
            "type": "public-key",
            "response": response,
        }

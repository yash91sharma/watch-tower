"""Shared RFC 8291/8292 test helpers for the fake Web Push relay and backend tests."""

import json
import os
import struct
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from wt.notify.webpush import VAPID_SUBJECT, WebPushError, b64url_decode, b64url_encode


@dataclass(frozen=True)
class SubscriberKeys:
    private_key: ec.EllipticCurvePrivateKey
    public_bytes: bytes
    auth_bytes: bytes

    @property
    def p256dh(self) -> str:
        return b64url_encode(self.public_bytes)

    @property
    def auth(self) -> str:
        return b64url_encode(self.auth_bytes)


def make_subscriber_keys() -> SubscriberKeys:
    """Create a browser subscriber P-256 keypair and 16-byte auth secret."""
    private_key = ec.generate_private_key(ec.SECP256R1())
    public_bytes = private_key.public_key().public_bytes(
        Encoding.X962, PublicFormat.UncompressedPoint
    )
    auth_bytes = os.urandom(16)
    return SubscriberKeys(private_key, public_bytes, auth_bytes)


def make_subscriber() -> tuple[ec.EllipticCurvePrivateKey, str, str]:
    """Return `(private_key, p256dh_b64url, auth_b64url)` for tests."""
    keys = make_subscriber_keys()
    return keys.private_key, keys.p256dh, keys.auth


def verify_vapid(authorization: str | None, expected_aud: str) -> str | None:
    """Verify an RFC 8292 ES256 VAPID header and return the base64url public key, or None."""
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


def decrypt_aes128gcm(
    body: bytes, ua_private: ec.EllipticCurvePrivateKey, auth_b64: str | bytes
) -> bytes:
    """Decrypt a single-record RFC 8291 + RFC 8188 `aes128gcm` Web Push body."""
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
    ua_public_bytes = ua_private.public_key().public_bytes(
        Encoding.X962, PublicFormat.UncompressedPoint
    )
    auth_bytes = b64url_decode(auth_b64) if isinstance(auth_b64, str) else auth_b64
    shared = ua_private.exchange(ec.ECDH(), as_public)
    ikm = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=auth_bytes,
        info=b"WebPush: info\x00" + ua_public_bytes + as_public_bytes,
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
    return padded[:-1]

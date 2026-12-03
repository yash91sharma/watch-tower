"""Tests for wt.notify.webpush: VAPID (RFC 8292), aes128gcm (RFC 8291) and endpoints."""

import json
import os
import socket

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fakes.push.crypto import decrypt_aes128gcm, make_subscriber, verify_vapid

from wt.notify.webpush import (
    MAX_ENDPOINT_LENGTH,
    VAPID_SUBJECT,
    VAPID_TTL_SECONDS,
    VapidKeys,
    WebPushError,
    b64url_decode,
    b64url_encode,
    encrypt_payload,
    endpoint_origin,
    generate_vapid_keys,
    is_valid_push_endpoint,
    validate_subscription_keys,
    vapid_auth_header,
)


def test_b64url_round_trip_and_validation() -> None:
    for size in (1, 2, 3, 16, 32, 65):
        raw = os.urandom(size)
        encoded = b64url_encode(raw)
        assert "=" not in encoded
        assert b64url_decode(encoded) == raw

    for bad in ("", "a", "ab=c", "ab+/", "٠٠٠٠"):
        with pytest.raises(WebPushError):
            b64url_decode(bad)


def test_generate_vapid_keys_and_sign_jwt() -> None:
    keys = generate_vapid_keys()
    other = generate_vapid_keys()
    assert keys != other
    assert len(b64url_decode(keys.public_key)) == 65
    assert len(b64url_decode(keys.private_key)) == 32

    header = vapid_auth_header(
        keys, "https://fcm.googleapis.com/fcm/send/abc?x=1", now_epoch=1_700_000_000
    )
    assert header.startswith("vapid t=")
    assert header.endswith(f", k={keys.public_key}")

    assert verify_vapid(header, "https://fcm.googleapis.com") == keys.public_key
    token = header.removeprefix("vapid t=").partition(", k=")[0]
    head_b64, claims_b64, _ = token.split(".")
    assert json.loads(b64url_decode(head_b64)) == {"typ": "JWT", "alg": "ES256"}
    assert json.loads(b64url_decode(claims_b64)) == {
        "aud": "https://fcm.googleapis.com",
        "exp": 1_700_000_000 + VAPID_TTL_SECONDS,
        "sub": VAPID_SUBJECT,
    }


def test_vapid_invalid_private_key_fails() -> None:
    pub = b64url_encode(b"\x04" + b"\x01" * 64)
    for priv in ("AA", b64url_encode(b"\x00" * 32)):
        with pytest.raises(WebPushError):
            vapid_auth_header(
                VapidKeys(public_key=pub, private_key=priv),
                "https://fcm.googleapis.com/fcm/send/1",
                1_700_000_000,
            )


def test_encrypt_payload_round_trips_utf8_json() -> None:
    ua_private, p256dh, auth = make_subscriber()
    validate_subscription_keys(p256dh, auth)
    payload = json.dumps(
        {"title": "Update: wéb 1.0 -> 1.2", "body": "Ready 🚀", "path": "/apps"}
    ).encode()

    first = encrypt_payload(payload, p256dh, auth)
    second = encrypt_payload(payload, p256dh, auth)

    assert first != second
    assert decrypt_aes128gcm(first, ua_private, auth) == payload
    assert decrypt_aes128gcm(second, ua_private, auth) == payload


@pytest.mark.parametrize(
    ("p256dh", "auth"),
    [
        ("bad!", b64url_encode(b"a" * 16)),
        (b64url_encode(b"short"), b64url_encode(b"a" * 16)),
        # 65 bytes with 0x04 prefix, not on P-256 curve.
        (b64url_encode(b"\x04" + b"\x00" * 64), b64url_encode(b"a" * 16)),
        # Compressed 33-byte point is rejected (Web Push requires 65-byte uncompressed).
        (
            b64url_encode(
                ec.derive_private_key(1, ec.SECP256R1())
                .public_key()
                .public_bytes(Encoding.X962, PublicFormat.CompressedPoint)
            ),
            b64url_encode(b"a" * 16),
        ),
        (
            b64url_encode(
                ec.derive_private_key(1, ec.SECP256R1())
                .public_key()
                .public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
            ),
            b64url_encode(b"short"),
        ),
    ],
)
def test_invalid_subscription_keys_fail(p256dh: str, auth: str) -> None:
    with pytest.raises(WebPushError):
        validate_subscription_keys(p256dh, auth)
    with pytest.raises(WebPushError):
        encrypt_payload(b"{}", p256dh, auth)


def test_endpoint_origin_keeps_non_default_port_only() -> None:
    assert endpoint_origin("https://fcm.googleapis.com:443/fcm/send/1") == (
        "https://fcm.googleapis.com"
    )
    assert endpoint_origin("http://push:8000/send/1?token=abc") == "http://push:8000"
    assert endpoint_origin("http://[::1]:8000/send/1") == "http://[::1]:8000"
    assert endpoint_origin("http://push:80/send/1") == "http://push"
    with pytest.raises(WebPushError):
        endpoint_origin("not-a-url")


def static_ip(ip: str) -> object:
    def resolve(
        _host: str, _port: object, *_args: object, **_kwargs: object
    ) -> list[tuple[int, int, int, str, tuple[str, int]]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, 0))]

    return resolve


@pytest.mark.parametrize(
    "url",
    [
        "https://fcm.googleapis.com/fcm/send/abc",
        "https://web.push.apple.com/QD9s/token",
        "https://updates.push.services.mozilla.com/wpush/v2/abc",
        "https://wns2-par02p.notify.windows.com/?token=xyz%3D1",
    ],
)
def test_allowed_vendor_endpoints_pass(
    url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", static_ip("203.0.113.10"))

    assert is_valid_push_endpoint(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "",
        "http://fcm.googleapis.com/fcm/send/abc",
        "https://evil.example.com/push",
        "https://push.apple.com/missing-sub",
        "https://.push.apple.com/leading-dot",
        "https://notify.windows.com/missing-sub",
        "https://",
        "https://fcm.googleapis.com/fcm/send/abc#frag",
        "https://user:pass@fcm.googleapis.com/fcm/send/abc",
        "https://fcm.googleapis.com/fcm/send/bad space",
        "https://fcm.googleapis.com:99999/fcm/send/abc",
        "https://fcm.googleapis.com/" + "a" * MAX_ENDPOINT_LENGTH,
    ],
)
def test_rejected_endpoints_fail(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", static_ip("203.0.113.10"))

    assert is_valid_push_endpoint(url) is False


def test_dns_rebinding_on_allowed_host_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", static_ip("127.0.0.1"))

    assert is_valid_push_endpoint("https://fcm.googleapis.com/fcm/send/abc") is False


def test_push_test_url_allows_only_matching_test_origin() -> None:
    test_url = "http://push:8000"

    assert is_valid_push_endpoint("http://push:8000/sub/1?k=v", push_test_url=test_url)
    assert not is_valid_push_endpoint("http://other:8000/sub/1", push_test_url=test_url)
    assert not is_valid_push_endpoint(
        "https://fcm.googleapis.com/fcm/send/1", push_test_url=test_url
    )

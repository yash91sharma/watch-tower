"""Tests for wt.notify.push: VAPID storage, subscription CRUD and async delivery."""

import json
from pathlib import Path

import httpx
import pytest
import respx
from fakes.push.crypto import decrypt_aes128gcm, make_subscriber
from pydantic import SecretStr
from sqlalchemy import Engine
from sqlmodel import Session, select

from wt.clock import FakeClock
from wt.config import Env
from wt.crypto import ENCRYPTED_PREFIX
from wt.db.models import Notification, NotificationKind, PushSubscription, Setting
from wt.notify.messages import Message
from wt.notify.push import (
    MAX_SUBSCRIPTIONS,
    SubscriptionLimitError,
    delete_subscription,
    endpoint_hash,
    get_or_create_vapid,
    list_subscriptions,
    save_subscription,
    send_all,
    send_custom,
)
from wt.notify.webpush import VAPID_SETTING_KEY

pytestmark = pytest.mark.anyio

TEST_URL = "http://push.test:8000"
MESSAGE = Message(
    title="web is unhealthy",
    body="web is unhealthy",
    path="/containers/web",
    priority="high",
)


def make_env(
    secret_key: SecretStr | None = None,
    push_test_url: str | None = TEST_URL,
) -> Env:
    return Env(
        data_dir=Path("."),
        secret_key=secret_key,
        push_test_url=push_test_url,
    )


def test_vapid_created_once_and_sealed_with_secret_key(db_engine: Engine) -> None:
    key = SecretStr("my-secret-key-with-32-chars-min!")
    first = get_or_create_vapid(db_engine, key)
    second = get_or_create_vapid(db_engine, key)

    assert first == second
    with Session(db_engine) as session:
        row = session.get(Setting, VAPID_SETTING_KEY)
    assert row is not None
    assert row.value["public_key"] == first.public_key
    assert row.value["private_key"].startswith(ENCRYPTED_PREFIX)
    assert first.private_key not in row.value["private_key"]


def test_subscription_crud_upsert_sealing_and_limit(
    db_engine: Engine, clock: FakeClock
) -> None:
    key = SecretStr("my-secret-key-with-32-chars-min!")
    _, p256dh, auth = make_subscriber()
    endpoint = f"{TEST_URL}/sub/1"

    assert list_subscriptions(db_engine) == []
    item = save_subscription(db_engine, endpoint, p256dh, auth, "Pixel 10 Pro", key)
    assert len(list_subscriptions(db_engine)) == 1
    assert item.endpoint_hash == endpoint_hash(endpoint)
    assert item.label == "Pixel 10 Pro"

    with Session(db_engine) as session:
        stored = session.get(PushSubscription, item.id)
    assert stored is not None
    assert stored.endpoint.startswith(ENCRYPTED_PREFIX)
    assert stored.p256dh.startswith(ENCRYPTED_PREFIX)
    assert stored.auth.startswith(ENCRYPTED_PREFIX)

    # Re-subscribing the same endpoint updates the row in place.
    clock.advance(60)
    updated = save_subscription(db_engine, endpoint, p256dh, auth, "Pixel Renamed", key)
    assert updated.id == item.id
    assert updated.label == "Pixel Renamed"
    assert len(list_subscriptions(db_engine)) == 1

    # Fill up to MAX_SUBSCRIPTIONS, then check the limit.
    for index in range(2, MAX_SUBSCRIPTIONS + 1):
        save_subscription(
            db_engine, f"{TEST_URL}/sub/{index}", p256dh, auth, f"Dev {index}", key
        )
    assert len(list_subscriptions(db_engine)) == MAX_SUBSCRIPTIONS
    with pytest.raises(SubscriptionLimitError):
        save_subscription(db_engine, f"{TEST_URL}/sub/999", p256dh, auth, "Extra", key)

    assert delete_subscription(db_engine, item.id) is True
    assert delete_subscription(db_engine, item.id) is False


async def test_zero_subscriptions_makes_no_http_calls(db_engine: Engine) -> None:
    with respx.mock:
        assert await send_all(MESSAGE, db_engine, make_env()) == "no_subscriptions"


async def test_send_all_encrypts_sets_headers_and_prunes_stale_rows(
    db_engine: Engine,
) -> None:
    key = SecretStr("my-secret-key-with-32-chars-min!")
    env = make_env(secret_key=key)
    priv_ok, pub_ok, auth_ok = make_subscriber()
    _, pub_gone, auth_gone = make_subscriber()
    _, pub_missing, auth_missing = make_subscriber()

    ok_sub = save_subscription(
        db_engine, f"{TEST_URL}/sub/ok", pub_ok, auth_ok, "Pixel", key
    )
    save_subscription(
        db_engine, f"{TEST_URL}/sub/gone", pub_gone, auth_gone, "Old tab", key
    )
    save_subscription(
        db_engine, f"{TEST_URL}/sub/missing", pub_missing, auth_missing, "Deleted", key
    )

    with respx.mock:
        ok_route = respx.post(f"{TEST_URL}/sub/ok").mock(
            return_value=httpx.Response(201)
        )
        respx.post(f"{TEST_URL}/sub/gone").mock(return_value=httpx.Response(410))
        respx.post(f"{TEST_URL}/sub/missing").mock(return_value=httpx.Response(404))

        sent = await send_all(MESSAGE, db_engine, env)

    assert sent == "sent"
    request = ok_route.calls.last.request
    assert request.headers["Content-Encoding"] == "aes128gcm"
    assert request.headers["Content-Type"] == "application/octet-stream"
    assert request.headers["TTL"] == "86400"
    assert request.headers["Urgency"] == "high"
    assert request.headers["Authorization"].startswith("vapid t=")
    decrypted = json.loads(decrypt_aes128gcm(request.content, priv_ok, auth_ok))
    assert decrypted == {
        "title": "web is unhealthy",
        "body": "web is unhealthy",
        "path": "/containers/web",
    }
    assert [item.id for item in list_subscriptions(db_engine)] == [ok_sub.id]


async def test_default_priority_also_uses_high_urgency(db_engine: Engine) -> None:
    """All WT pushes show a notification, so Android must not hold them in Doze."""
    _, pub, auth = make_subscriber()
    save_subscription(db_engine, f"{TEST_URL}/sub/1", pub, auth, "Pixel", None)
    normal = Message(title="Update", body="Body", path="/apps", priority="default")

    with respx.mock:
        route = respx.post(f"{TEST_URL}/sub/1").mock(return_value=httpx.Response(201))

        assert await send_all(normal, db_engine, make_env()) == "sent"

    assert route.calls.last.request.headers["Urgency"] == "high"


@pytest.mark.parametrize("failure", ["500", "410", "timeout", "redirect"])
async def test_all_failed_deliveries_return_false(
    db_engine: Engine, failure: str, caplog: pytest.LogCaptureFixture
) -> None:
    _, pub, auth = make_subscriber()
    save_subscription(db_engine, f"{TEST_URL}/sub/1", pub, auth, "Pixel", None)

    with respx.mock:
        if failure == "500":
            respx.post(f"{TEST_URL}/sub/1").mock(return_value=httpx.Response(500))
        elif failure == "410":
            respx.post(f"{TEST_URL}/sub/1").mock(return_value=httpx.Response(410))
        elif failure == "redirect":
            respx.post(f"{TEST_URL}/sub/1").mock(
                return_value=httpx.Response(302, headers={"Location": "http://evil"})
            )
        else:
            respx.post(f"{TEST_URL}/sub/1").mock(
                side_effect=httpx.ReadTimeout("timeout")
            )

        assert await send_all(MESSAGE, db_engine, make_env()) == "failed"

    if failure == "410":
        assert list_subscriptions(db_engine) == []
    else:
        assert len(list_subscriptions(db_engine)) == 1
        assert "Web Push" in caplog.text


async def test_wrong_secret_key_returns_false_and_logs_error(
    db_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    _, pub, auth = make_subscriber()
    save_subscription(
        db_engine,
        f"{TEST_URL}/sub/1",
        pub,
        auth,
        "Pixel",
        SecretStr("right-secret-key-with-32-chars!!"),
    )

    sent = await send_all(
        MESSAGE, db_engine, make_env(SecretStr("wrong-secret-key-with-32-chars!!"))
    )

    assert sent == "failed"
    assert "Cannot open Web Push secrets" in caplog.text


async def test_blocked_endpoint_at_send_time_is_skipped(
    db_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    _, pub, auth = make_subscriber()
    save_subscription(db_engine, f"{TEST_URL}/sub/1", pub, auth, "Pixel", None)

    # Without push_test_url, an http:// endpoint is blocked.
    sent = await send_all(MESSAGE, db_engine, make_env(push_test_url=None))

    assert sent == "failed"
    assert "Blocked Web Push endpoint" in caplog.text


async def test_corrupt_subscription_keys_do_not_abort_other_devices(
    db_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    _, pub_ok, auth_ok = make_subscriber()
    bad = save_subscription(
        db_engine, f"{TEST_URL}/sub/bad", pub_ok, auth_ok, "Corrupt", None
    )
    save_subscription(db_engine, f"{TEST_URL}/sub/ok", pub_ok, auth_ok, "Good", None)
    with Session(db_engine) as session:
        row = session.get(PushSubscription, bad.id)
        assert row is not None
        row.p256dh = "not-valid-base64-key"
        session.add(row)
        session.commit()

    with respx.mock:
        ok_route = respx.post(f"{TEST_URL}/sub/ok").mock(
            return_value=httpx.Response(201)
        )
        sent = await send_all(MESSAGE, db_engine, make_env())

    assert sent == "sent"
    assert ok_route.called
    assert "Cannot encrypt Web Push message" in caplog.text


@pytest.mark.parametrize(("reply", "status"), [(201, "sent"), (500, "failed")])
async def test_send_custom_saves_only_a_sent_message_in_the_inbox(
    db_engine: Engine, clock: FakeClock, reply: int, status: str
) -> None:
    _, pub, auth = make_subscriber()
    save_subscription(db_engine, f"{TEST_URL}/sub/1", pub, auth, "Pixel", None)

    with respx.mock:
        respx.post(f"{TEST_URL}/sub/1").mock(return_value=httpx.Response(reply))

        assert await send_custom(MESSAGE, db_engine, make_env()) == status

    with Session(db_engine) as session:
        rows = session.exec(select(Notification)).all()
    expected = [(NotificationKind.CUSTOM, MESSAGE.title)] if status == "sent" else []
    assert [(row.kind, row.title) for row in rows] == expected

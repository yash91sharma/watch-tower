"""Tests for health notifications (respx)."""

import json
from pathlib import Path

import httpx
import pytest
import respx
from fakes.push.crypto import decrypt_aes128gcm, make_subscriber
from sqlalchemy import Engine

from wt.clock import FakeClock
from wt.config import Env
from wt.db.models import EventKind
from wt.notify.dispatch import notify_health, notify_health_at_stop
from wt.notify.push import get_or_create_vapid, save_subscription
from wt.notify.queue import PushQueue

pytestmark = pytest.mark.anyio

PUSH_URL = "http://push.test:8000"
ENDPOINT = f"{PUSH_URL}/sub/1"
START_MS = 1_767_225_600_000  # The start time of the fake clock.
ENV = Env(data_dir=Path("."), push_test_url=PUSH_URL)


@pytest.mark.parametrize(
    ("kind", "title"),
    [
        (EventKind.BECAME_UNHEALTHY, "web is unhealthy"),
        (EventKind.RESTART_LOOP, "web restarts in a loop"),
        (EventKind.RECOVERED_HEALTH, "web is healthy again"),
        (EventKind.RECOVERED_LOOP, "web does not restart now"),
    ],
)
async def test_each_change_sends_one_message(
    db_engine: Engine, clock: FakeClock, kind: EventKind, title: str
) -> None:
    priv, pub, auth = make_subscriber()
    save_subscription(db_engine, ENDPOINT, pub, auth, "Pixel", None)
    with respx.mock:
        route = respx.post(ENDPOINT).mock(return_value=httpx.Response(201))

        await notify_health("web", kind, PushQueue(db_engine, ENV), db_engine, ENV)

    assert route.call_count == 1
    request = route.calls.last.request
    assert request.headers["Urgency"] == "high"
    payload = json.loads(decrypt_aes128gcm(request.content, priv, auth))
    assert payload == {
        "title": title,
        "body": title,
        "path": "/containers/web",
        "timestamp": START_MS,
    }


async def test_a_permanent_fault_is_logged(
    db_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    _, pub, auth = make_subscriber()
    save_subscription(db_engine, ENDPOINT, pub, auth, "Pixel", None)
    with respx.mock:
        respx.post(ENDPOINT).mock(return_value=httpx.Response(403))

        await notify_health(
            "web", EventKind.BECAME_UNHEALTHY, PushQueue(db_engine, ENV), db_engine, ENV
        )

    assert "The health message for web is not sent" in caplog.text


async def test_no_subscriptions_sends_nothing_and_logs_nothing(
    db_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    with respx.mock:
        await notify_health(
            "web", EventKind.BECAME_UNHEALTHY, PushQueue(db_engine, ENV), db_engine, ENV
        )

    assert "not sent" not in caplog.text


async def test_the_detail_is_the_body(db_engine: Engine, clock: FakeClock) -> None:
    priv, pub, auth = make_subscriber()
    save_subscription(db_engine, ENDPOINT, pub, auth, "Pixel", None)
    with respx.mock:
        route = respx.post(ENDPOINT).mock(return_value=httpx.Response(201))

        await notify_health(
            "web",
            EventKind.CRASHED,
            PushQueue(db_engine, ENV),
            db_engine,
            ENV,
            detail="Exit code 3.",
        )

    payload = json.loads(
        decrypt_aes128gcm(route.calls.last.request.content, priv, auth)
    )
    assert payload == {
        "title": "web crashed",
        "body": "Exit code 3.",
        "path": "/containers/web",
        "timestamp": START_MS,
    }


async def test_a_message_that_wt_cannot_save_is_still_sent(
    db_engine: Engine, clock: FakeClock, request: pytest.FixtureRequest
) -> None:
    _, pub, auth = make_subscriber()
    save_subscription(db_engine, ENDPOINT, pub, auth, "Pixel", None)
    get_or_create_vapid(db_engine, None)
    queue = PushQueue(db_engine, ENV)
    request.getfixturevalue("full_disk")
    with respx.mock:
        route = respx.post(ENDPOINT).mock(return_value=httpx.Response(201))

        await notify_health("web", EventKind.CRASHED, queue, db_engine, ENV)
        await notify_health_at_stop([("db", EventKind.CRASHED, None)], queue, db_engine)

    assert route.call_count == 2

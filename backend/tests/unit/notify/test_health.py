"""Tests for health notifications (respx)."""

import json
from pathlib import Path

import httpx
import pytest
import respx
from sqlalchemy import Engine

from tests.unit.notify.test_webpush import decrypt_aes128gcm, make_subscriber
from wt.config import Env
from wt.db.models import EventKind
from wt.notify.health import notify_health
from wt.notify.push import save_subscription

pytestmark = pytest.mark.anyio

PUSH_URL = "http://push.test:8000"
ENDPOINT = f"{PUSH_URL}/sub/1"
ENV = Env(data_dir=Path("."), push_test_url=PUSH_URL)


@pytest.mark.parametrize(
    ("kind", "title", "urgency"),
    [
        (EventKind.BECAME_UNHEALTHY, "web is unhealthy", "high"),
        (EventKind.RESTART_LOOP, "web restarts in a loop", "high"),
        (EventKind.RECOVERED_HEALTH, "web is healthy again", "normal"),
        (EventKind.RECOVERED_LOOP, "web does not restart now", "normal"),
    ],
)
async def test_each_change_sends_one_message(
    db_engine: Engine, kind: EventKind, title: str, urgency: str
) -> None:
    priv, pub, auth = make_subscriber()
    save_subscription(db_engine, ENDPOINT, pub, auth, "Pixel", None)
    with respx.mock:
        route = respx.post(ENDPOINT).mock(return_value=httpx.Response(201))

        await notify_health("web", kind, db_engine, ENV)

    assert route.call_count == 1
    request = route.calls.last.request
    assert request.headers["Urgency"] == urgency
    payload = json.loads(decrypt_aes128gcm(request.content, priv, auth))
    assert payload == {"title": title, "body": title, "path": "/containers/web"}


async def test_a_failed_send_is_logged(
    db_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    _, pub, auth = make_subscriber()
    save_subscription(db_engine, ENDPOINT, pub, auth, "Pixel", None)
    with respx.mock:
        respx.post(ENDPOINT).mock(return_value=httpx.Response(500))

        await notify_health("web", EventKind.BECAME_UNHEALTHY, db_engine, ENV)

    assert "The health message for web is not sent" in caplog.text


async def test_no_subscriptions_sends_nothing_and_logs_nothing(
    db_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    with respx.mock:
        await notify_health("web", EventKind.BECAME_UNHEALTHY, db_engine, ENV)

    assert "not sent" not in caplog.text

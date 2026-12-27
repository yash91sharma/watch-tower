"""Tests for update notifications after a check run (respx, clock)."""

import asyncio
import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import respx
from cryptography.hazmat.primitives.asymmetric import ec
from fakes.push.crypto import decrypt_aes128gcm, make_subscriber
from sqlalchemy import Engine
from sqlmodel import Session, select

from wt.bus import Bus, Topic
from wt.clock import FakeClock
from wt.config import Env
from wt.db import LOCAL_HOST_ID
from wt.db.models import Container, RepoCache, Severity, SummaryStatus, Update
from wt.notify.dispatch import notify_updates
from wt.notify.history import list_notifications
from wt.notify.push import save_subscription
from wt.notify.queue import PushQueue

pytestmark = pytest.mark.anyio

PUSH_URL = "http://push.test:8000"
ENDPOINT = f"{PUSH_URL}/sub/1"
ENV = Env(data_dir=Path("."), push_test_url=PUSH_URL)


def add_update(
    engine: Engine,
    clock: FakeClock,
    name: str,
    severity: Severity = Severity.NORMAL,
    to: str = "1.2",
    summary: str | None = None,
    summary_status: SummaryStatus = SummaryStatus.OK,
) -> None:
    with Session(engine) as session:
        container = Container(
            host_id=LOCAL_HOST_ID, name=name, tag="1.0", release_source=f"o/{name}"
        )
        session.add(container)
        session.merge(
            RepoCache(repo=f"o/{name}", latest_tag="1.2", fetched_at=clock.now())
        )
        session.commit()
        assert container.id is not None
        session.add(
            Update(
                container_id=container.id,
                from_version="1.0",
                to_version=to,
                severity=severity,
                summary=f"Summary {name}" if summary is None else summary,
                summary_status=summary_status,
                release_notes="notes",
            )
        )
        session.commit()


def notified(engine: Engine) -> dict[str, bool]:
    with Session(engine) as session:
        rows = session.exec(
            select(Container.name, Update.to_version, Update.notified_at).join(
                Container
            )
        )
        return {f"{name}:{to}": at is not None for name, to, at in rows}


@pytest.fixture
def subscriber(db_engine: Engine) -> tuple[ec.EllipticCurvePrivateKey, str]:
    priv, pub, auth = make_subscriber()
    save_subscription(db_engine, ENDPOINT, pub, auth, "Pixel", None)
    return priv, auth


async def test_one_update_sends_one_message(
    db_engine: Engine,
    clock: FakeClock,
    subscriber: tuple[ec.EllipticCurvePrivateKey, str],
) -> None:
    priv, auth = subscriber
    add_update(db_engine, clock, "web")
    with respx.mock:
        route = respx.post(ENDPOINT).mock(return_value=httpx.Response(201))

        await notify_updates(PushQueue(db_engine, ENV), db_engine)

    request = route.calls.last.request
    assert route.call_count == 1
    assert request.headers["Urgency"] == "high"
    payload = json.loads(decrypt_aes128gcm(request.content, priv, auth))
    assert payload == {
        "title": "Update: web 1.0 -> 1.2",
        "body": "Summary web",
        "path": "/containers/web",
        "timestamp": 1_767_225_600_000,
    }
    assert notified(db_engine) == {"web:1.2": True}


async def test_failed_summary_notifies_summary_not_available(
    db_engine: Engine,
    clock: FakeClock,
    subscriber: tuple[ec.EllipticCurvePrivateKey, str],
) -> None:
    priv, auth = subscriber
    add_update(
        db_engine,
        clock,
        "web",
        summary="",
        summary_status=SummaryStatus.FAILED,
    )
    with respx.mock:
        route = respx.post(ENDPOINT).mock(return_value=httpx.Response(201))

        await notify_updates(PushQueue(db_engine, ENV), db_engine)

    payload = json.loads(
        decrypt_aes128gcm(route.calls.last.request.content, priv, auth)
    )
    assert payload["body"] == "Update available - summary not available"


async def test_two_updates_send_one_digest(
    db_engine: Engine,
    clock: FakeClock,
    subscriber: tuple[ec.EllipticCurvePrivateKey, str],
) -> None:
    priv, auth = subscriber
    add_update(db_engine, clock, "web")
    add_update(db_engine, clock, "db", Severity.CRITICAL)
    with respx.mock:
        route = respx.post(ENDPOINT).mock(return_value=httpx.Response(201))

        await notify_updates(PushQueue(db_engine, ENV), db_engine)

    request = route.calls.last.request
    assert route.call_count == 1
    assert request.headers["Urgency"] == "high"
    payload = json.loads(decrypt_aes128gcm(request.content, priv, auth))
    assert payload["title"] == "2 updates"
    assert payload["path"] == "/apps"
    assert notified(db_engine) == {"web:1.2": True, "db:1.2": True}


async def test_a_second_run_sends_nothing(
    db_engine: Engine, clock: FakeClock, subscriber: tuple[object, str]
) -> None:
    add_update(db_engine, clock, "web")
    with respx.mock:
        route = respx.post(ENDPOINT).mock(return_value=httpx.Response(201))

        await notify_updates(PushQueue(db_engine, ENV), db_engine)
        clock.advance(timedelta(hours=24).total_seconds())
        await notify_updates(PushQueue(db_engine, ENV), db_engine)

    assert route.call_count == 1


async def test_a_waiting_update_is_not_sent_twice(
    db_engine: Engine,
    clock: FakeClock,
    subscriber: tuple[ec.EllipticCurvePrivateKey, str],
) -> None:
    priv, auth = subscriber
    queue = PushQueue(db_engine, ENV)
    bus = Bus()
    add_update(db_engine, clock, "web")
    with respx.mock, bus.subscribe([Topic.NOTIFICATION]) as events:
        route = respx.post(ENDPOINT).mock(return_value=httpx.Response(500))
        await notify_updates(queue, db_engine, bus)
        assert notified(db_engine) == {"web:1.2": False}
        assert list_notifications(db_engine) == (0, [])

        # The next check run finds a new update. It sends only this one.
        route.mock(return_value=httpx.Response(201))
        add_update(db_engine, clock, "db")
        await notify_updates(queue, db_engine, bus)
        assert (await asyncio.wait_for(events.get(), 1)).topic is Topic.NOTIFICATION

    # The failed try of "web", then "web" from the queue, then "db".
    assert route.call_count == 3
    last = json.loads(decrypt_aes128gcm(route.calls.last.request.content, priv, auth))
    assert last["title"] == "Update: db 1.0 -> 1.2"
    assert notified(db_engine) == {"web:1.2": True, "db:1.2": True}
    unread, _ = list_notifications(db_engine)
    assert unread == 2


async def test_the_next_check_sends_an_update_that_the_queue_dropped(
    db_engine: Engine, clock: FakeClock, subscriber: tuple[object, str]
) -> None:
    queue = PushQueue(db_engine, ENV)
    add_update(db_engine, clock, "web")
    with respx.mock:
        route = respx.post(ENDPOINT).mock(return_value=httpx.Response(500))
        await notify_updates(queue, db_engine)
        for minutes in (1, 15, 60):
            clock.advance(minutes * 60)
            await queue.retry_due()
        assert notified(db_engine) == {"web:1.2": False}

        route.mock(return_value=httpx.Response(201))
        await notify_updates(queue, db_engine)

    assert route.call_count == 5
    assert notified(db_engine) == {"web:1.2": True}


async def test_no_subscriptions_keeps_updates_pending(
    db_engine: Engine, clock: FakeClock
) -> None:
    add_update(db_engine, clock, "web")
    with respx.mock:
        await notify_updates(PushQueue(db_engine, ENV), db_engine)

    assert notified(db_engine) == {"web:1.2": False}


async def test_a_stale_row_is_not_sent(
    db_engine: Engine, clock: FakeClock, subscriber: tuple[object, str]
) -> None:
    add_update(db_engine, clock, "web", to="1.1")
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(ENDPOINT).mock(return_value=httpx.Response(201))

        await notify_updates(PushQueue(db_engine, ENV), db_engine)

    assert not route.called
    assert notified(db_engine) == {"web:1.1": False}


async def test_an_excluded_container_gets_no_message(
    db_engine: Engine,
    clock: FakeClock,
    subscriber: tuple[ec.EllipticCurvePrivateKey, str],
) -> None:
    priv, auth = subscriber
    add_update(db_engine, clock, "web")
    add_update(db_engine, clock, "secret")
    with Session(db_engine) as session:
        row = session.exec(select(Container).where(Container.name == "secret")).one()
        row.enabled = False
        session.add(row)
        session.commit()
    with respx.mock:
        route = respx.post(ENDPOINT).mock(return_value=httpx.Response(201))

        await notify_updates(PushQueue(db_engine, ENV), db_engine)

    assert route.call_count == 1
    payload = json.loads(
        decrypt_aes128gcm(route.calls.last.request.content, priv, auth)
    )
    assert payload["title"] == "Update: web 1.0 -> 1.2"
    assert notified(db_engine) == {"web:1.2": True, "secret:1.2": False}

"""Unit tests for wt.notify.history and dispatch notification recording."""

import asyncio
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import respx
from fakes.push.crypto import make_subscriber
from sqlalchemy import Engine
from sqlmodel import Session, col, update

from wt.bus import Bus, Topic
from wt.clock import FakeClock
from wt.config import Env
from wt.db import LOCAL_HOST_ID
from wt.db.models import (
    Container,
    EventKind,
    Notification,
    NotificationKind,
    RepoCache,
    Severity,
    Update,
)
from wt.notify.dispatch import (
    notify_custom,
    notify_health,
    notify_resource_alert,
    notify_updates,
)
from wt.notify.history import (
    MAX_LIST_ITEMS,
    add_notification,
    clear_notifications,
    delete_notification,
    list_notifications,
    mark_all_read,
    record_notification,
)
from wt.notify.messages import Message
from wt.notify.push import save_subscription
from wt.notify.queue import PushQueue


def test_record_list_read_delete_and_clear(db_engine: Engine, clock: FakeClock) -> None:
    record_notification(
        db_engine,
        kind=NotificationKind.ALERT,
        message=Message(title="CPU high", body="90%", path="/", priority="high"),
    )
    clock.advance(timedelta(minutes=1).total_seconds())
    record_notification(
        db_engine,
        kind=NotificationKind.UPDATE,
        message=Message(title="Update web", body="1.0 -> 1.1", path="/containers/web"),
    )
    unread, items = list_notifications(db_engine)
    assert unread == 2
    assert [item.title for item in items] == ["Update web", "CPU high"]
    first_id = items[1].id
    assert first_id is not None

    mark_all_read(db_engine)
    unread_after, _ = list_notifications(db_engine)
    assert unread_after == 0

    assert delete_notification(db_engine, first_id) is True
    assert delete_notification(db_engine, first_id) is False
    _, remaining = list_notifications(db_engine)
    assert [item.title for item in remaining] == ["Update web"]

    clear_notifications(db_engine)
    unread_end, empty = list_notifications(db_engine)
    assert unread_end == 0
    assert empty == []


@pytest.mark.anyio
async def test_dispatch_publishes_notification_topic_and_logs_failures(
    db_engine: Engine, clock: FakeClock
) -> None:
    push_url = "http://push.test:8000"
    endpoint = f"{push_url}/sub/1"
    env = Env(data_dir=Path("."), push_test_url=push_url)
    _, pub, auth = make_subscriber()
    save_subscription(db_engine, endpoint, pub, auth, "Pixel", None)
    bus = Bus()

    with respx.mock, bus.subscribe([Topic.NOTIFICATION]) as sub:
        respx.post(endpoint).mock(return_value=httpx.Response(500))
        await notify_health(
            "web",
            EventKind.BECAME_UNHEALTHY,
            PushQueue(db_engine, env),
            db_engine,
            env,
            bus,
        )
        assert (
            await asyncio.wait_for(sub.get(), timeout=1)
        ).topic is Topic.NOTIFICATION

        await notify_resource_alert(
            title="VM CPU high",
            body="90%",
            severity=Severity.CRITICAL,
            container_name=None,
            queue=PushQueue(db_engine, env),
            engine=db_engine,
        )

    with Session(db_engine) as session:
        c = Container(
            host_id=LOCAL_HOST_ID, name="web", tag="1.0", release_source="o/web"
        )
        session.add(c)
        session.merge(RepoCache(repo="o/web", latest_tag="1.2", fetched_at=clock.now()))
        session.commit()
        assert c.id is not None
        session.add(
            Update(
                container_id=c.id,
                from_version="1.0",
                to_version="1.2",
                severity=Severity.NORMAL,
                summary="Fix",
                release_notes="notes",
            )
        )
        session.commit()

    with respx.mock, bus.subscribe([Topic.NOTIFICATION]) as sub:
        respx.post(endpoint).mock(return_value=httpx.Response(201))
        await notify_updates(PushQueue(db_engine, env), db_engine, bus)
        assert (
            await asyncio.wait_for(sub.get(), timeout=1)
        ).topic is Topic.NOTIFICATION


def test_the_filters_and_the_limit_apply_to_all_rows(
    db_engine: Engine, clock: FakeClock
) -> None:
    with Session(db_engine) as session:
        add_notification(
            session,
            kind=NotificationKind.ALERT,
            message=Message(title="Old alert", body="", path="/"),
        )
        for i in range(MAX_LIST_ITEMS):
            clock.advance(1)
            add_notification(
                session,
                kind=NotificationKind.UPDATE,
                message=Message(title=f"Update {i}", body="", path="/"),
            )
        session.exec(
            update(Notification)
            .where(col(Notification.kind) == NotificationKind.UPDATE)
            .values(read_at=clock.now())
        )
        session.commit()

    unread, alerts = list_notifications(db_engine, kind=NotificationKind.ALERT)
    _, unread_rows = list_notifications(db_engine, unread_only=True)
    _, newest = list_notifications(db_engine, limit=2)

    assert unread == 1
    assert [row.title for row in alerts] == ["Old alert"]
    assert [row.title for row in unread_rows] == ["Old alert"]
    assert [row.title for row in newest] == ["Update 99", "Update 98"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("reply", "status", "saved"),
    [(201, "sent", True), (500, "queued", True), (403, "failed", False)],
)
async def test_notify_custom_saves_a_sent_or_queued_message(
    db_engine: Engine, clock: FakeClock, reply: int, status: str, saved: bool
) -> None:
    push_url = "http://push.test:8000"
    env = Env(data_dir=Path("."), push_test_url=push_url)
    _, pub, auth = make_subscriber()
    save_subscription(db_engine, f"{push_url}/sub/1", pub, auth, "Pixel", None)
    message = Message(title="Backup failed", body="exit 1")
    queue = PushQueue(db_engine, env)

    with respx.mock:
        respx.post(f"{push_url}/sub/1").mock(return_value=httpx.Response(reply))
        assert await notify_custom(message, queue, db_engine) == status

    _, rows = list_notifications(db_engine)
    expected = [(NotificationKind.CUSTOM, "Backup failed")] if saved else []
    assert [(row.kind, row.title) for row in rows] == expected


@pytest.mark.anyio
async def test_a_permanent_fault_of_an_alert_push_is_logged(
    db_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    push_url = "http://push.test:8000"
    env = Env(data_dir=Path("."), push_test_url=push_url)
    _, pub, auth = make_subscriber()
    save_subscription(db_engine, f"{push_url}/sub/1", pub, auth, "Pixel", None)

    with respx.mock:
        respx.post(f"{push_url}/sub/1").mock(return_value=httpx.Response(403))
        await notify_resource_alert(
            title="VM CPU high",
            body="90%",
            severity=Severity.NORMAL,
            container_name=None,
            queue=PushQueue(db_engine, env),
            engine=db_engine,
        )

    assert "The resource alert message 'VM CPU high' is not sent" in caplog.text

"""Event-driven notification dispatch: health changes and update summaries.

WT can stop while messages wait for the LLM text. Then they get the fixed text: WT adds
them to the bell, and tries to send them for STOP_SECONDS.
"""

import asyncio
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, col, update

from wt import clock
from wt.bus import Bus, Topic
from wt.config import Env
from wt.db import local_containers
from wt.db.models import EventKind, NotificationKind, Severity, Update
from wt.docker.types import DockerApi
from wt.notify.health_text import health_text
from wt.notify.history import add_notification, record_notification
from wt.notify.messages import (
    Message,
    UpdateInfo,
    digest_message,
    health_message,
    resource_alert_message,
    update_message,
)
from wt.notify.queue import OnSent, PushQueue, SendStatus
from wt.versions.cache import status_caches
from wt.versions.updates import current_updates

log = logging.getLogger(__name__)

# The time for the last pushes when WT stops. Docker kills WT 10 s after the stop starts:
# the open requests, the health messages and the alerts use this time one after the other.
STOP_SECONDS = 2

# (container name, change, detail). The detail is the notification body, or None.
HealthChange = tuple[str, EventKind, str | None]


@dataclass(frozen=True)
class PendingUpdate:
    update_id: int
    info: UpdateInfo


async def _record(
    kind: NotificationKind, message: Message, engine: Engine, bus: Bus | None
) -> None:
    """Add the message to the bell. If this fails (for example the disk is full), the push
    must still go out.
    """
    try:
        await asyncio.to_thread(record_notification, engine, kind=kind, message=message)
    except SQLAlchemyError as error:
        log.error("Cannot add a message to the bell: %s", error)
        return
    if bus is not None:
        bus.publish(Topic.NOTIFICATION)


async def notify_health(
    name: str,
    kind: EventKind,
    queue: PushQueue,
    engine: Engine,
    env: Env,
    bus: Bus | None = None,
    detail: str | None = None,
    docker_factory: Callable[[], DockerApi] | None = None,
) -> None:
    """Record and send one Web Push message for a health change. With a Docker client,
    the LLM writes the text (if an LLM is set).
    """
    message = health_message(name, kind, detail)
    if docker_factory is not None:
        try:
            text = await health_text(name, kind, detail, engine, env, docker_factory)
        except asyncio.CancelledError:
            await notify_health_at_stop([(name, kind, detail)], queue, engine)
            raise
        if text is not None:
            message = replace(message, body=text)
    await _record(NotificationKind.HEALTH, message, engine, bus)
    if await queue.send(message) == "failed":
        log.warning("The health message for %s is not sent (%s)", name, kind.value)


async def notify_health_at_stop(
    changes: Sequence[HealthChange], queue: PushQueue, engine: Engine
) -> None:
    """WT stops: record and send these messages with the fixed text."""
    messages = [health_message(*change) for change in changes]
    # The bell first: it needs no network.
    for message in messages:
        await _record(NotificationKind.HEALTH, message, engine, None)
    await _send_at_stop(messages, queue)


async def _send_at_stop(
    messages: Sequence[Message], queue: PushQueue, on_sent: OnSent | None = None
) -> None:
    try:
        async with asyncio.timeout(STOP_SECONDS):
            for message in messages:
                await queue.send(message, on_sent=on_sent)
    except TimeoutError:
        log.warning("WT stops. It did not send all push messages. The bell has them.")


async def notify_resource_alert(
    *,
    title: str,
    body: str,
    severity: Severity,
    container_name: str | None,
    queue: PushQueue,
    engine: Engine,
    bus: Bus | None = None,
    on_sent: OnSent | None = None,
    at_stop: bool = False,
) -> None:
    """Record a resource alert notification and send Web Push. `on_sent` runs when the
    first device gets it. `at_stop`: WT stops, so there is not much time.
    """
    message = resource_alert_message(title, body, severity, container_name)
    await _record(NotificationKind.ALERT, message, engine, bus)
    if at_stop:
        await _send_at_stop([message], queue, on_sent)
        return
    if await queue.send(message, on_sent=on_sent) == "failed":
        log.warning("The resource alert message %r is not sent", title)


async def notify_custom(
    message: Message,
    queue: PushQueue,
    engine: Engine,
    bus: Bus | None = None,
    *,
    retry: bool = True,
) -> SendStatus:
    """Send a message of a script (`wt notify`, `POST /api/push/send`) to all devices.

    Record it if a device got it or WT tries again.
    """
    status = await queue.send(message, retry=retry)
    if status in ("sent", "queued"):
        await _record(NotificationKind.CUSTOM, message, engine, bus)
    return status


async def notify_updates(
    queue: PushQueue, engine: Engine, bus: Bus | None = None
) -> None:
    """Send pending updates (single message or digest). Record them and mark them notified
    when the first device gets the message.
    """
    waiting = queue.waiting_update_ids()
    pending = [
        item
        for item in await asyncio.to_thread(pending_updates, engine)
        if item.update_id not in waiting
    ]
    if not pending:
        return
    infos = [item.info for item in pending]
    message = update_message(infos[0]) if len(infos) == 1 else digest_message(infos)
    update_ids = frozenset(item.update_id for item in pending)

    async def on_sent() -> None:
        await asyncio.to_thread(_record_and_mark_notified, engine, message, update_ids)
        if bus is not None:
            bus.publish(Topic.NOTIFICATION)

    await queue.send(message, on_sent=on_sent, update_ids=update_ids)


def pending_updates(engine: Engine) -> list[PendingUpdate]:
    """The current updates with no message yet, by container name."""
    pending: list[PendingUpdate] = []
    with Session(engine) as session:
        containers = [row for row in local_containers(session) if row.enabled]
        updates = current_updates(session, containers, status_caches(session))
        for container in containers:
            update_row = updates.get(container.name)
            if (
                update_row is None
                or update_row.notified_at is not None
                or update_row.id is None
            ):
                continue
            info = UpdateInfo(
                container.name,
                update_row.from_version,
                update_row.to_version,
                update_row.severity,
                update_row.summary,
                update_row.summary_status,
            )
            pending.append(PendingUpdate(update_row.id, info))
    return pending


def _record_and_mark_notified(
    engine: Engine, message: Message, update_ids: frozenset[int]
) -> None:
    now = clock.now()
    with Session(engine) as session:
        add_notification(session, kind=NotificationKind.UPDATE, message=message)
        session.exec(
            update(Update).where(col(Update.id).in_(update_ids)).values(notified_at=now)
        )
        session.commit()

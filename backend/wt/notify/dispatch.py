"""Event-driven notification dispatch: health changes and update summaries."""

import asyncio
import logging
from dataclasses import dataclass

from sqlalchemy import Engine
from sqlmodel import Session, col, update

from wt import clock
from wt.config import Env
from wt.db import local_containers
from wt.db.models import EventKind, Update
from wt.notify.messages import (
    UpdateInfo,
    digest_message,
    health_message,
    update_message,
)
from wt.notify.push import send_all
from wt.versions.cache import status_caches
from wt.versions.updates import current_updates

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PendingUpdate:
    update_id: int
    info: UpdateInfo


async def notify_health(
    name: str,
    kind: EventKind,
    engine: Engine,
    env: Env,
) -> None:
    """Send one Web Push message for a health change. Do nothing with no subscriptions."""
    if await send_all(health_message(name, kind), engine, env) == "failed":
        log.warning("The health message for %s is not sent (%s)", name, kind.value)


async def notify_updates(engine: Engine, env: Env) -> None:
    """Send pending updates (single message or digest) and mark them notified on success."""
    pending = await asyncio.to_thread(pending_updates, engine)
    if not pending:
        return
    infos = [item.info for item in pending]
    message = update_message(infos[0]) if len(infos) == 1 else digest_message(infos)
    if await send_all(message, engine, env) == "sent":
        await asyncio.to_thread(
            _mark_notified, engine, [item.update_id for item in pending]
        )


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


def _mark_notified(engine: Engine, update_ids: list[int]) -> None:
    now = clock.now()
    with Session(engine) as session:
        session.exec(
            update(Update).where(col(Update.id).in_(update_ids)).values(notified_at=now)
        )
        session.commit()

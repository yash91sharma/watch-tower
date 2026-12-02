"""Health notifications: one Web Push message for each health state change, at once."""

import asyncio
import logging

from sqlalchemy import Engine

from wt.config import Env
from wt.db.models import EventKind
from wt.notify.messages import health_message
from wt.notify.push import has_subscriptions, send_all

log = logging.getLogger(__name__)


async def notify_health(
    name: str,
    kind: EventKind,
    engine: Engine,
    env: Env,
) -> None:
    """Send the message. Log a fail. With no push subscriptions, do nothing."""
    if not await asyncio.to_thread(has_subscriptions, engine):
        return
    if not await send_all(health_message(name, kind), engine, env):
        log.warning("The health message for %s is not sent (%s)", name, kind.value)

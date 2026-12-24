"""Cleanup worker: each hour, delete expired sessions, old events, and old metric and log rows."""

import asyncio

from sqlalchemy import Engine
from sqlmodel import Session, col, delete

from wt import clock
from wt.db.models import (
    ALERT_MAX_AGE,
    ERROR_TYPE_MAX_AGE,
    EVENT_MAX_AGE,
    METRIC_MAX_AGE,
    NOTIFICATION_MAX_AGE,
    AuthSession,
    ContainerSample,
    ErrorType,
    ErrorTypeCount,
    Event,
    LogSample,
    Notification,
    ResourceAlert,
    VmSample,
)

INTERVAL_SECONDS = 3600


def delete_old_rows(engine: Engine) -> None:
    """Delete expired sessions, old events, alerts and notifications, expired metric and
    log rows, and old error types (with their counts).
    """
    now = clock.now()
    with Session(engine) as session:
        session.exec(delete(AuthSession).where(col(AuthSession.expires) <= now))
        session.exec(delete(Event).where(col(Event.time) < now - EVENT_MAX_AGE))
        session.exec(
            delete(ResourceAlert).where(
                col(ResourceAlert.resolved_at).is_not(None),
                col(ResourceAlert.resolved_at) < now - ALERT_MAX_AGE,
            )
        )
        session.exec(
            delete(Notification).where(
                col(Notification.created_at) < now - NOTIFICATION_MAX_AGE
            )
        )
        for tier, max_age in METRIC_MAX_AGE.items():
            for table in (ContainerSample, VmSample, LogSample):
                session.exec(
                    delete(table).where(
                        col(table.tier) == tier, col(table.time) < now - max_age
                    )
                )
        error_cutoff = now - ERROR_TYPE_MAX_AGE
        session.exec(
            delete(ErrorTypeCount).where(col(ErrorTypeCount.time) < error_cutoff)
        )
        session.exec(delete(ErrorType).where(col(ErrorType.last_seen) < error_cutoff))
        session.commit()


async def run(engine: Engine) -> None:
    """Clean up at start, then each hour."""
    while True:
        await asyncio.to_thread(delete_old_rows, engine)
        await clock.sleep(INTERVAL_SECONDS)

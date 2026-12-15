"""Saved notification history for the header bell inbox."""

from sqlalchemy import Engine, func
from sqlmodel import Session, col, delete, select, update

from wt import clock
from wt.db.models import Notification, NotificationKind, NotificationPriority
from wt.notify.messages import Message

MAX_LIST_ITEMS = 100


def add_notification(
    session: Session, *, kind: NotificationKind, message: Message
) -> Notification:
    """Add one notification row to `session`. The caller commits."""
    row = Notification(
        kind=kind,
        priority=NotificationPriority(message.priority),
        title=message.title,
        body=message.body,
        path=message.path,
        created_at=clock.now(),
        read_at=None,
    )
    session.add(row)
    return row


def record_notification(
    engine: Engine, *, kind: NotificationKind, message: Message
) -> None:
    """Persist one sent notification in SQLite."""
    with Session(engine) as session:
        add_notification(session, kind=kind, message=message)
        session.commit()


def count_unread_notifications(session: Session) -> int:
    """Return the count of unread notifications in `session`."""
    return int(
        session.exec(
            select(func.count())
            .select_from(Notification)
            .where(col(Notification.read_at).is_(None))
        ).one()
    )


def list_notifications(
    engine: Engine,
    *,
    kind: NotificationKind | None = None,
    unread_only: bool = False,
    limit: int = MAX_LIST_ITEMS,
) -> tuple[int, list[Notification]]:
    """Return `(unread_count, newest notifications)`.

    The filters (`kind`, `unread_only`) and `limit` apply to the rows. The unread count
    is for all rows.
    """
    statement = select(Notification)
    if kind is not None:
        statement = statement.where(col(Notification.kind) == kind)
    if unread_only:
        statement = statement.where(col(Notification.read_at).is_(None))
    statement = statement.order_by(
        col(Notification.created_at).desc(), col(Notification.id).desc()
    ).limit(limit)
    with Session(engine) as session:
        unread = count_unread_notifications(session)
        rows = list(session.exec(statement).all())
    return unread, rows


def mark_all_read(engine: Engine) -> None:
    """Mark all unread notifications as read."""
    now = clock.now()
    with Session(engine) as session:
        session.exec(
            update(Notification)
            .where(col(Notification.read_at).is_(None))
            .values(read_at=now)
        )
        session.commit()


def delete_notification(engine: Engine, notification_id: int) -> bool:
    """Delete one notification by id. False if not found."""
    with Session(engine) as session:
        result = session.exec(
            delete(Notification).where(col(Notification.id) == notification_id)
        )
        session.commit()
        return result.rowcount == 1


def clear_notifications(engine: Engine) -> None:
    """Delete all saved notifications."""
    with Session(engine) as session:
        session.exec(delete(Notification))
        session.commit()

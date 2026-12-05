"""/api/notifications: unified notification inbox for the top-bar bell."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel

from wt.api.deps import Ctx
from wt.bus import Topic
from wt.db.models import Notification, NotificationKind, NotificationPriority
from wt.notify.history import (
    clear_notifications,
    delete_notification,
    list_notifications,
    mark_all_read,
)

router = APIRouter(prefix="/notifications", tags=["notifications"])

NotificationId = Annotated[int, Path(ge=1, le=1_000_000_000)]

_KIND_LABELS: dict[NotificationKind, str] = {
    NotificationKind.ALERT: "Alert",
    NotificationKind.HEALTH: "Health",
    NotificationKind.UPDATE: "Update",
    NotificationKind.CUSTOM: "Custom",
}


class NotificationOut(BaseModel):
    id: int
    kind: NotificationKind
    kind_label: str
    priority: NotificationPriority
    title: str
    body: str
    path: str
    created_at: datetime
    read: bool


class NotificationsOut(BaseModel):
    unread_count: int
    items: list[NotificationOut]


def _to_out(row: Notification) -> NotificationOut:
    assert row.id is not None  # noqa: S101
    return NotificationOut(
        id=row.id,
        kind=row.kind,
        kind_label=_KIND_LABELS[row.kind],
        priority=row.priority,
        title=row.title,
        body=row.body,
        path=row.path,
        created_at=row.created_at,
        read=row.read_at is not None,
    )


@router.get("")
def get_notifications(ctx: Ctx) -> NotificationsOut:
    """List saved notifications, newest first, with unread count."""
    unread, rows = list_notifications(ctx.engine)
    return NotificationsOut(
        unread_count=unread,
        items=[_to_out(row) for row in rows],
    )


@router.post("/read", status_code=204)
def read_all_notifications(ctx: Ctx) -> None:
    """Mark all unread notifications as read."""
    mark_all_read(ctx.engine)
    ctx.bus.publish(Topic.NOTIFICATION)


@router.delete("/{notification_id}", status_code=204)
def remove_notification(notification_id: NotificationId, ctx: Ctx) -> None:
    """Delete one saved notification."""
    if not delete_notification(ctx.engine, notification_id):
        raise HTTPException(404, "Notification not found")
    ctx.bus.publish(Topic.NOTIFICATION)


@router.delete("", status_code=204)
def remove_all_notifications(ctx: Ctx) -> None:
    """Clear all saved notifications."""
    clear_notifications(ctx.engine)
    ctx.bus.publish(Topic.NOTIFICATION)

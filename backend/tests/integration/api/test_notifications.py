"""Tests for /api/notifications and Topic.NOTIFICATION SSE."""

import asyncio
from datetime import timedelta

import httpx
import pytest
from fastapi import FastAPI

from wt.bus import Topic
from wt.clock import FakeClock
from wt.context import AppContext
from wt.db.models import NotificationKind
from wt.notify.history import record_notification
from wt.notify.messages import Message

pytestmark = pytest.mark.anyio


async def test_notifications_require_auth(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/notifications")).status_code == 401
    assert (await client.post("/api/notifications/read")).status_code == 401
    assert (await client.delete("/api/notifications/1")).status_code == 401
    assert (await client.delete("/api/notifications")).status_code == 401


async def test_list_mark_read_delete_and_clear_publish_sse(
    app: FastAPI, user_client: httpx.AsyncClient, clock: FakeClock
) -> None:
    ctx: AppContext = app.state.ctx
    empty = await user_client.get("/api/notifications")
    assert empty.status_code == 200
    assert empty.json() == {"unread_count": 0, "items": []}

    first = record_notification(
        ctx.engine,
        kind=NotificationKind.ALERT,
        message=Message(
            title="VM CPU high",
            body="immich_ml uses 80% CPU.",
            path="/containers/immich_ml",
            priority="high",
        ),
    )
    clock.advance(timedelta(minutes=2).total_seconds())
    second = record_notification(
        ctx.engine,
        kind=NotificationKind.UPDATE,
        message=Message(
            title="Update: web 1.0 -> 1.1",
            body="Fixes a crash.",
            path="/containers/web",
        ),
    )
    assert first.id is not None
    assert second.id is not None

    listed = (await user_client.get("/api/notifications")).json()
    assert listed["unread_count"] == 2
    assert [item["kind_label"] for item in listed["items"]] == ["Update", "Alert"]
    assert [item["read"] for item in listed["items"]] == [False, False]

    with ctx.bus.subscribe([Topic.NOTIFICATION]) as sub:
        res_read = await user_client.post("/api/notifications/read")
        assert res_read.status_code == 204
        assert (
            await asyncio.wait_for(sub.get(), timeout=1)
        ).topic is Topic.NOTIFICATION

    after_read = (await user_client.get("/api/notifications")).json()
    assert after_read["unread_count"] == 0
    assert all(item["read"] is True for item in after_read["items"])

    with ctx.bus.subscribe([Topic.NOTIFICATION]) as sub:
        res_del = await user_client.delete(f"/api/notifications/{first.id}")
        assert res_del.status_code == 204
        assert (
            await asyncio.wait_for(sub.get(), timeout=1)
        ).topic is Topic.NOTIFICATION
    assert (
        await user_client.delete(f"/api/notifications/{first.id}")
    ).status_code == 404

    with ctx.bus.subscribe([Topic.NOTIFICATION]) as sub:
        res_clear = await user_client.delete("/api/notifications")
        assert res_clear.status_code == 204
        assert (
            await asyncio.wait_for(sub.get(), timeout=1)
        ).topic is Topic.NOTIFICATION
    assert (await user_client.get("/api/notifications")).json() == {
        "unread_count": 0,
        "items": [],
    }

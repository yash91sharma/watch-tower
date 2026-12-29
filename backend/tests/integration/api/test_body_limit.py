"""Tests for the size limit of a request body: a large body must not fill the memory."""

from collections.abc import AsyncGenerator
from typing import Any

import httpx
import pytest

from wt.api import MAX_BODY_BYTES
from wt.api.config_file import MAX_CONTAINERS, MAX_IMPORT_BYTES
from wt.config import Settings

pytestmark = pytest.mark.anyio

JSON = {"Content-Type": "application/json"}
CHUNK = b" " * 16_384


class Body:
    """A body with no Content-Length. It counts the bytes that WT reads."""

    def __init__(self, size: int) -> None:
        self.size = size
        self.sent = 0

    async def __aiter__(self) -> AsyncGenerator[bytes]:
        while self.sent < self.size:
            self.sent += len(CHUNK)
            yield CHUNK


@pytest.mark.parametrize(
    ("path", "limit"),
    [
        ("/api/auth/login", MAX_BODY_BYTES),
        ("/api/auth/passkey/finish", MAX_BODY_BYTES),
        ("/api/push/send", MAX_BODY_BYTES),
        ("/api/config/import", MAX_IMPORT_BYTES),
    ],
)
async def test_wt_stops_the_read_of_a_large_body_with_no_login(
    client: httpx.AsyncClient, path: str, limit: int
) -> None:
    body = Body(limit * 4)

    response = await client.post(path, content=body, headers=JSON)

    assert response.status_code == 413
    assert response.json() == {
        "error": "Content Too Large",
        "detail": "Content Too Large",
    }
    assert response.headers["x-content-type-options"] == "nosniff"
    assert body.sent <= limit + len(CHUNK)


async def test_a_large_content_length_gets_413(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/auth/login", content=b" " * (MAX_BODY_BYTES + 1), headers=JSON
    )

    assert response.status_code == 413


async def test_the_largest_config_file_is_not_too_large(
    user_client: httpx.AsyncClient,
) -> None:
    url = "http://app/"
    container: dict[str, Any] = {
        "release_source": f"dockerhub:{'n' * 100}/{'r' * 100}",
        "source_confirmed": True,
        "uptime_url": url + "x" * (500 - len(url)),
        "uptime_interval_minutes": 1440,
        "uptime_failures": 10,
        "crash_alert": False,
        "crash_wait_minutes": 1440,
        "alert_errors": False,
        "alert_slow": False,
        "alert_log_errors": False,
        "alert_auth": False,
        "alert_error_percent": 12.345678,
        "alert_min_requests": 1_000_000,
        "alert_p95_ms": 5000,
        "alert_error_lines": 1_000_000,
        "alert_failed_logins": 1_000_000,
    }
    config = {
        "format_version": 1,
        "settings": Settings().model_dump(),
        "containers": [
            {"name": f"{index:0255}", **container} for index in range(MAX_CONTAINERS)
        ],
    }

    response = await user_client.post("/api/config/import", json=config)

    assert int(response.request.headers["content-length"]) > MAX_BODY_BYTES
    assert response.status_code == 200

"""Tests for the security headers on all responses."""

import httpx
import pytest
from fastapi import FastAPI

from tests.integration.api.asgi_stream import open_stream
from wt.auth import sessions
from wt.context import AppContext

EXPECTED = {
    "content-security-policy": (
        "default-src 'self'; img-src 'self' data:; "
        "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'; object-src 'none'"
    ),
    "x-content-type-options": "nosniff",
    "referrer-policy": "same-origin",
    "strict-transport-security": "max-age=31536000",
}


@pytest.mark.anyio
@pytest.mark.parametrize("path", ["/api/health", "/api/no-such-route"])
async def test_security_headers_on_api_responses(
    client: httpx.AsyncClient, path: str
) -> None:
    response = await client.get(path)

    for name, value in EXPECTED.items():
        assert response.headers[name] == value
    assert response.headers["cache-control"] == "no-store, private"


@pytest.mark.anyio
async def test_sse_keeps_its_own_cache_control(app: FastAPI) -> None:
    ctx: AppContext = app.state.ctx
    browser = sessions.new_browser_token()
    tab, _ = sessions.create_session(ctx.engine, browser)
    cookie = f"{sessions.BROWSER_COOKIE}={browser}"

    async with open_stream(app, "/api/stream", cookie, f"Bearer {tab}") as stream:
        assert stream.headers["cache-control"] == "no-store, no-cache, private"
        assert stream.headers["strict-transport-security"] == "max-age=31536000"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://other.example.com"},
        {"Origin": "null"},
        {"Origin": "https://wt/path"},
        {"Origin": "https://wt", "Host": "bad host"},
        {"Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Site": "cross-site"},
    ],
)
async def test_csrf_blocks_cross_origin_and_same_site_mutations(
    user_client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    response = await user_client.post("/api/checks", headers=headers)

    assert response.status_code == 403
    assert response.json()["detail"] == "Cross-origin request is not allowed"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store, private"


@pytest.mark.anyio
async def test_csrf_allows_same_origin_mutation_and_get(
    user_client: httpx.AsyncClient,
) -> None:
    get_res = await user_client.get(
        "/api/settings",
        headers={"Origin": "https://other.example.com", "Sec-Fetch-Site": "cross-site"},
    )
    post_res = await user_client.post(
        "/api/auth/logout",
        headers={"Origin": "https://wt", "Sec-Fetch-Site": "same-origin"},
    )

    assert get_res.status_code == 200
    assert post_res.status_code == 204


@pytest.mark.anyio
@pytest.mark.parametrize(
    "content_type",
    ["text/plain", "application/x-www-form-urlencoded", "multipart/form-data"],
)
async def test_csrf_blocks_non_json_content_type_on_api_mutation(
    user_client: httpx.AsyncClient, content_type: str
) -> None:
    response = await user_client.post(
        "/api/config/import?dry_run=false",
        content=b"{}",
        headers={"Content-Type": content_type},
    )

    assert response.status_code == 415
    assert response.json()["detail"] == "Use Content-Type: application/json"
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.anyio
async def test_csrf_does_not_block_bearer_push_send(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post(
        "/api/push/send",
        json={"title": "Hi", "body": "Body"},
        headers={"Origin": "https://other.example.com", "Sec-Fetch-Site": "cross-site"},
    )

    # Reaches push route auth check (401 when WT_PUSH_TOKEN is unset), not 403 CSRF.
    assert response.status_code == 401


@pytest.mark.anyio
async def test_csrf_allows_json_with_parameters(user_client: httpx.AsyncClient) -> None:
    response = await user_client.post(
        "/api/auth/logout",
        content=b"{}",
        headers={"Content-Type": "application/json; charset=utf-8; x=1"},
    )

    assert response.status_code == 204

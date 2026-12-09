"""Tests for the protected /api/mcp-tokens management routes."""

import httpx
import pytest

from wt.auth.mcp_tokens import MAX_MCP_TOKENS, TOKEN_PREFIX


@pytest.mark.anyio
async def test_mcp_tokens_routes_require_session(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/mcp-tokens")).status_code == 401
    assert (
        await client.post("/api/mcp-tokens", json={"label": "A"})
    ).status_code == 401
    assert (
        await client.patch("/api/mcp-tokens/1", json={"allow_logs": True})
    ).status_code == 401
    assert (await client.delete("/api/mcp-tokens/1")).status_code == 401


@pytest.mark.anyio
async def test_mcp_tokens_crud_lifecycle(user_client: httpx.AsyncClient) -> None:
    initial = await user_client.get("/api/mcp-tokens")
    assert initial.status_code == 200
    assert initial.json() == {"endpoint_path": "/mcp", "tokens": []}

    created = await user_client.post(
        "/api/mcp-tokens", json={"label": "  Open WebUI Home  "}
    )
    assert created.status_code == 201
    body = created.json()
    assert body["secret"].startswith(TOKEN_PREFIX)
    token = body["token"]
    assert token["label"] == "Open WebUI Home"
    assert token["allow_logs"] is False
    assert token["last_used"] is None
    assert "token_hash" not in token
    assert "secret" not in token
    token_id = token["id"]

    listed = await user_client.get("/api/mcp-tokens")
    assert listed.status_code == 200
    assert listed.json()["tokens"] == [token]

    patched = await user_client.patch(
        f"/api/mcp-tokens/{token_id}", json={"allow_logs": True}
    )
    assert patched.status_code == 200
    assert patched.json()["allow_logs"] is True

    missing_patch = await user_client.patch(
        "/api/mcp-tokens/9999", json={"allow_logs": False}
    )
    assert missing_patch.status_code == 404

    removed = await user_client.delete(f"/api/mcp-tokens/{token_id}")
    assert removed.status_code == 204
    assert (await user_client.delete(f"/api/mcp-tokens/{token_id}")).status_code == 404
    assert (await user_client.get("/api/mcp-tokens")).json()["tokens"] == []


@pytest.mark.anyio
async def test_mcp_tokens_validation_and_limit(user_client: httpx.AsyncClient) -> None:
    blank = await user_client.post("/api/mcp-tokens", json={"label": "   "})
    assert blank.status_code == 422
    extra = await user_client.post(
        "/api/mcp-tokens", json={"label": "Ok", "unexpected": True}
    )
    assert extra.status_code == 422

    for index in range(MAX_MCP_TOKENS):
        resp = await user_client.post(
            "/api/mcp-tokens", json={"label": f"Client {index}", "allow_logs": True}
        )
        assert resp.status_code == 201

    overflow = await user_client.post("/api/mcp-tokens", json={"label": "Overflow"})
    assert overflow.status_code == 409

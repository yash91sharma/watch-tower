"""Tests for MCP Bearer token storage and verification."""

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

from wt.auth import admin, sessions
from wt.auth.mcp_tokens import (
    DISPLAY_PREFIX_LEN,
    MAX_MCP_TOKENS,
    TOKEN_PREFIX,
    McpTokenLimitError,
    authenticate_mcp_token,
    create_mcp_token,
    delete_mcp_token,
    list_mcp_tokens,
    update_mcp_token,
)
from wt.clock import FakeClock
from wt.db.models import McpToken


def test_create_list_and_store_only_hash(db_engine: Engine, clock: FakeClock) -> None:
    first, secret = create_mcp_token(db_engine, "Open WebUI Home")
    clock.advance(300)
    second, _ = create_mcp_token(db_engine, "Local Agent", allow_logs=True)

    assert secret.startswith(TOKEN_PREFIX)
    assert first.token_prefix == secret[:DISPLAY_PREFIX_LEN]
    assert first.label == "Open WebUI Home"
    assert first.allow_logs is False
    assert first.last_used is None
    assert second.allow_logs is True

    items = list_mcp_tokens(db_engine)
    assert [item.id for item in items] == [first.id, second.id]

    with Session(db_engine) as session:
        row = session.exec(select(McpToken).where(McpToken.id == first.id)).one()
    assert row.token_hash == sessions.hash_token(secret)
    assert row.token_hash != secret


def test_create_enforces_token_limit(db_engine: Engine) -> None:
    for index in range(MAX_MCP_TOKENS):
        create_mcp_token(db_engine, f"Client {index}")

    with pytest.raises(McpTokenLimitError):
        create_mcp_token(db_engine, "One Too Many")


def test_authenticate_updates_last_used_and_rejects_bad_tokens(
    db_engine: Engine, clock: FakeClock
) -> None:
    assert authenticate_mcp_token(db_engine, f"{TOKEN_PREFIX}missing") is None

    created, secret = create_mcp_token(db_engine, "Open WebUI")
    clock.advance(600)

    matched = authenticate_mcp_token(db_engine, secret)
    assert matched is not None
    assert matched.id == created.id
    assert matched.last_used == clock.now()

    assert authenticate_mcp_token(db_engine, "not-a-wtm-token") is None
    assert authenticate_mcp_token(db_engine, f"{TOKEN_PREFIX}{'a' * 200}") is None
    assert authenticate_mcp_token(db_engine, f"{TOKEN_PREFIX}wrong") is None


def test_update_and_delete_token(db_engine: Engine) -> None:
    created, secret = create_mcp_token(db_engine, "Agent", allow_logs=False)

    updated = update_mcp_token(db_engine, created.id, allow_logs=True)
    assert updated is not None
    assert updated.allow_logs is True
    assert update_mcp_token(db_engine, 9999, allow_logs=False) is None

    assert delete_mcp_token(db_engine, created.id) is True
    assert delete_mcp_token(db_engine, created.id) is False
    assert authenticate_mcp_token(db_engine, secret) is None


def test_reset_admin_deletes_mcp_tokens_but_revoke_sessions_keeps_them(
    db_engine: Engine,
) -> None:
    _, secret = create_mcp_token(db_engine, "Open WebUI")
    sessions.create_session(db_engine, sessions.new_browser_token())

    sessions.delete_all_sessions(db_engine)
    assert authenticate_mcp_token(db_engine, secret) is not None

    admin.reset_admin(db_engine)
    assert list_mcp_tokens(db_engine) == []
    assert authenticate_mcp_token(db_engine, secret) is None

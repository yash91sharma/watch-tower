"""Named Bearer tokens for the read-only MCP endpoint.

WT shows each generated token one time and stores only its SHA-256 hash in SQLite.
Each token carries a per-client `allow_logs` flag.
"""

import secrets
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Engine, func
from sqlmodel import Session, col, select

from wt import clock
from wt.auth.sessions import hash_token
from wt.db.models import McpToken

TOKEN_PREFIX = "wtm_"  # noqa: S105
TOKEN_BYTES = 32
DISPLAY_PREFIX_LEN = 10
MAX_TOKEN_LENGTH = 128
MAX_MCP_TOKENS = 20


class McpTokenLimitError(Exception):
    """Too many MCP tokens are saved."""


@dataclass(frozen=True)
class McpTokenItem:
    """Public metadata of one saved MCP token. Never holds the secret or hash."""

    id: int
    label: str
    token_prefix: str
    allow_logs: bool
    created: datetime
    last_used: datetime | None


def _to_item(row: McpToken) -> McpTokenItem:
    assert row.id is not None  # noqa: S101
    return McpTokenItem(
        id=row.id,
        label=row.label,
        token_prefix=row.token_prefix,
        allow_logs=row.allow_logs,
        created=row.created,
        last_used=row.last_used,
    )


def create_mcp_token(
    engine: Engine, label: str, *, allow_logs: bool = False
) -> tuple[McpTokenItem, str]:
    """Create and save a named MCP token. Return `(item, plaintext_secret)`."""
    secret = f"{TOKEN_PREFIX}{secrets.token_urlsafe(TOKEN_BYTES)}"
    now = clock.now()
    with Session(engine) as session:
        count = session.exec(select(func.count()).select_from(McpToken)).one()
        if count >= MAX_MCP_TOKENS:
            raise McpTokenLimitError(f"At most {MAX_MCP_TOKENS} MCP tokens can exist.")
        row = McpToken(
            token_hash=hash_token(secret),
            token_prefix=secret[:DISPLAY_PREFIX_LEN],
            label=label,
            allow_logs=allow_logs,
            created=now,
            last_used=None,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        return _to_item(row), secret


def list_mcp_tokens(engine: Engine) -> list[McpTokenItem]:
    """Return all saved MCP tokens, oldest first."""
    with Session(engine) as session:
        rows = session.exec(select(McpToken).order_by(col(McpToken.id))).all()
        return [_to_item(row) for row in rows]


def update_mcp_token(
    engine: Engine, token_id: int, *, allow_logs: bool
) -> McpTokenItem | None:
    """Update `allow_logs` on one token. Return the updated item or None if missing."""
    with Session(engine) as session:
        row = session.get(McpToken, token_id)
        if row is None:
            return None
        row.allow_logs = allow_logs
        session.add(row)
        session.commit()
        session.refresh(row)
        return _to_item(row)


def delete_mcp_token(engine: Engine, token_id: int) -> bool:
    """Delete one MCP token by id. Return False if not found."""
    with Session(engine) as session:
        row = session.get(McpToken, token_id)
        if row is None:
            return False
        session.delete(row)
        session.commit()
        return True


def authenticate_mcp_token(engine: Engine, plaintext: str) -> McpTokenItem | None:
    """Verify a Bearer token, update `last_used`, and return its item or None."""
    if not plaintext.startswith(TOKEN_PREFIX) or len(plaintext) > MAX_TOKEN_LENGTH:
        return None
    digest = hash_token(plaintext)
    with Session(engine) as session:
        row = session.exec(
            select(McpToken).where(McpToken.token_hash == digest)
        ).first()
        if row is None:
            return None
        row.last_used = clock.now()
        session.add(row)
        session.commit()
        session.refresh(row)
        return _to_item(row)

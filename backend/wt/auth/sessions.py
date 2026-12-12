"""Per-tab login sessions.

Every session needs two tokens: a browser cookie (`wt_browser`) and a per-tab Bearer
token kept in browser memory. The DB stores only their SHA-256 hashes, so a copy of the
DB cannot log in. A session expires after 5 minutes with no user activity, capped at 12
hours from creation.
"""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from typing import TypeIs

from sqlalchemy import Engine
from sqlmodel import Session, delete

from wt import clock
from wt.db.models import AuthSession

BROWSER_COOKIE = "wt_browser"
LEGACY_COOKIE = "wt_session"
TOKEN_BYTES = 32
MIN_BROWSER_TOKEN_LEN = 32
MAX_BROWSER_TOKEN_LEN = 128
MAX_IDLE = timedelta(minutes=5)
MAX_LIFETIME = timedelta(hours=12)
STEP_UP_WINDOW = timedelta(minutes=5)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_browser_token() -> str:
    """Create a random token for the HttpOnly browser cookie."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def is_valid_browser_token(token: str | None) -> bool:
    """True when `token` has a valid length for the browser cookie."""
    return (
        token is not None
        and MIN_BROWSER_TOKEN_LEN <= len(token) <= MAX_BROWSER_TOKEN_LEN
    )


def create_session(engine: Engine, browser_token: str) -> tuple[str, datetime]:
    """Create a per-tab session bound to `browser_token`. Return `(tab_token, expires)`."""
    tab_token = secrets.token_urlsafe(TOKEN_BYTES)
    now = clock.now()
    expires = now + MAX_IDLE
    with Session(engine) as session:
        session.add(
            AuthSession(
                token_hash=hash_token(tab_token),
                browser_hash=hash_token(browser_token),
                created=now,
                expires=expires,
                last_seen=now,
                verified_at=now,
            )
        )
        session.commit()
    return tab_token, expires


def _matches(
    row: AuthSession | None, browser_hash: str, now: datetime
) -> TypeIs[AuthSession]:
    return (
        row is not None
        and row.expires > now
        and hmac.compare_digest(row.browser_hash, browser_hash)
    )


def is_recently_verified(row: AuthSession, now: datetime) -> bool:
    """True when `row` completed login or step-up confirmation inside STEP_UP_WINDOW."""
    return row.verified_at + STEP_UP_WINDOW > now


def is_session_valid(engine: Engine, browser_hash: str, token_hash: str) -> bool:
    """True if the session exists, matches `browser_hash` and is not expired. Read-only."""
    now = clock.now()
    with Session(engine) as session:
        row = session.get(AuthSession, token_hash)
        return _matches(row, browser_hash, now)


def get_valid_session(
    engine: Engine, browser_token: str, tab_token: str
) -> AuthSession | None:
    """Return the session row when valid and bound to `browser_token`. Read-only."""
    now = clock.now()
    browser_hash = hash_token(browser_token)
    with Session(engine) as session:
        row = session.get(AuthSession, hash_token(tab_token))
        return row if _matches(row, browser_hash, now) else None


def touch_session(
    engine: Engine, browser_token: str, tab_token: str
) -> AuthSession | None:
    """Extend a valid session by MAX_IDLE, capped at MAX_LIFETIME. Return the row or None."""
    now = clock.now()
    browser_hash = hash_token(browser_token)
    with Session(engine, expire_on_commit=False) as session:
        row = session.get(AuthSession, hash_token(tab_token))
        if not _matches(row, browser_hash, now):
            return None
        row.last_seen = now
        row.expires = min(now + MAX_IDLE, row.created + MAX_LIFETIME)
        session.commit()
    return row


def verify_session(engine: Engine, token_hash: str) -> tuple[datetime, datetime] | None:
    """Record a fresh step-up verification on an active session. Return `(expires, verified_until)`."""
    now = clock.now()
    with Session(engine) as session:
        row = session.get(AuthSession, token_hash)
        if row is None or row.expires <= now:
            return None
        row.verified_at = now
        row.last_seen = now
        row.expires = min(now + MAX_IDLE, row.created + MAX_LIFETIME)
        expires = row.expires
        session.commit()
    return expires, now + STEP_UP_WINDOW


def delete_session(engine: Engine, browser_token: str, tab_token: str) -> str | None:
    """Delete the session when it matches `browser_token`. Return its token_hash or None."""
    token_hash = hash_token(tab_token)
    browser_hash = hash_token(browser_token)
    with Session(engine) as session:
        row = session.get(AuthSession, token_hash)
        if row is None or not hmac.compare_digest(row.browser_hash, browser_hash):
            return None
        session.delete(row)
        session.commit()
    return token_hash


def delete_all_sessions(engine: Engine) -> None:
    """Delete every active login session."""
    with Session(engine) as session:
        session.exec(delete(AuthSession))
        session.commit()

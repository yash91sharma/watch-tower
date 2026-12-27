"""Route dependencies and helpers: the app context, container lookup, and split-token
session auth (`wt_browser` cookie + `Authorization: Bearer <tab_token>`).
"""

from typing import Annotated, Literal, TypedDict

from fastapi import Cookie, Depends, HTTPException, Path, Request, Response
from pydantic import StringConstraints
from sqlmodel import Session

from wt import clock
from wt.auth import sessions
from wt.auth.admin import load_admin
from wt.config import StripText
from wt.context import AppContext
from wt.db import find_container
from wt.db.models import Admin, AuthSession, Container
from wt.docker.inventory import Inventory, LiveContainer

READ_ONLY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
REAUTH_HEADER = "X-WT-Reauth-Required"


class _CookieAttributes(TypedDict):
    httponly: bool
    secure: bool
    samesite: Literal["lax", "strict", "none"]
    path: str


# The same attributes to set and to delete a cookie: else the browser keeps it.
_COOKIE_ATTRIBUTES: _CookieAttributes = {
    "httponly": True,
    "secure": True,
    "samesite": "strict",
    "path": "/",
}


async def get_ctx(request: Request) -> AppContext:
    """The app context from the lifespan."""
    return request.app.state.ctx


Ctx = Annotated[AppContext, Depends(get_ctx)]
BrowserCookie = Annotated[str | None, Cookie(alias=sessions.BROWSER_COOKIE)]
ResourceId = Annotated[int, Path(ge=1, le=1_000_000_000)]
LabelStr = Annotated[str, StripText, StringConstraints(min_length=1, max_length=64)]


def bearer_token(header: str | None) -> str | None:
    """Return the Bearer token from an HTTP Authorization header, or None."""
    if not header:
        return None
    scheme, _, value = header.strip().partition(" ")
    token = value.strip()
    if scheme.lower() != "bearer" or not token or " " in token:
        return None
    return token


def session_tokens(request: Request, wt_browser: str | None) -> tuple[str, str] | None:
    """Return `(wt_browser, tab_token)` when both split-token proofs are present."""
    tab_token = bearer_token(request.headers.get("authorization"))
    if wt_browser is None or tab_token is None:
        return None
    return wt_browser, tab_token


def require_admin(ctx: AppContext) -> Admin:
    """The admin row. 409 before the setup."""
    admin = load_admin(ctx.engine)
    if admin is None:
        raise HTTPException(409, "Set up the admin first")
    return admin


def get_container(session: Session, name: str) -> Container:
    """The container row by name. 404 if WT does not know it or it is excluded."""
    row = find_container(session, name)
    if row is None or not row.enabled:
        raise HTTPException(404, f"No container {name!r}")
    return row


def get_live(
    session: Session, inventory: Inventory, name: str
) -> tuple[Container, LiveContainer]:
    """The row and the live state of a container that is not excluded. 404 if it is not
    in Docker now.
    """
    row = get_container(session, name)
    live = inventory.get(name)
    if live is None:
        raise HTTPException(404, f"No container {name!r}")
    return row, live


def require_session(
    request: Request, ctx: Ctx, wt_browser: BrowserCookie = None
) -> AuthSession:
    """401 with no valid split-token session. Read-only for GET; writes extend expiry."""
    tokens = session_tokens(request, wt_browser)
    if tokens is None:
        raise HTTPException(401, "Log in first")
    browser, tab = tokens
    if request.method in READ_ONLY_METHODS:
        row = sessions.get_valid_session(ctx.engine, browser, tab)
    else:
        row = sessions.touch_session(ctx.engine, browser, tab)
    if row is None:
        raise HTTPException(401, "Log in first")
    return row


ActiveSession = Annotated[AuthSession, Depends(require_session)]


def require_recent_auth(session: ActiveSession) -> None:
    """403 when the active session has passed the step-up confirmation window."""
    if not sessions.is_recently_verified(session, clock.now()):
        raise HTTPException(
            403,
            "Confirm your identity to continue.",
            headers={REAUTH_HEADER: "true"},
        )


def is_api_path(path: str) -> bool:
    """True when `path` targets the HTTP API."""
    return path == "/api" or path.startswith("/api/")


def is_backend_path(path: str) -> bool:
    """True when `path` targets the HTTP API or the MCP endpoint."""
    return is_api_path(path) or path == "/mcp"


def set_browser_cookie(response: Response, token: str) -> None:
    """Set the HttpOnly browser-session cookie (no Max-Age so browser close drops it)."""
    response.set_cookie(sessions.BROWSER_COOKIE, token, **_COOKIE_ATTRIBUTES)


def clear_browser_cookie(response: Response) -> None:
    """Delete the browser cookie."""
    response.delete_cookie(sessions.BROWSER_COOKIE, **_COOKIE_ATTRIBUTES)


def clear_legacy_cookie(response: Response) -> None:
    """Delete the legacy wt_session cookie from older WT releases."""
    response.delete_cookie(sessions.LEGACY_COOKIE, **_COOKIE_ATTRIBUTES)

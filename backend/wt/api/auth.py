"""Auth routes: state, first setup, login, passkey login, keepalive and logout."""

import logging
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from wt.api.deps import (
    BrowserCookie,
    Ctx,
    bearer_token,
    clear_browser_cookie,
    clear_legacy_cookie,
    set_browser_cookie,
)
from wt.api.passkeys import AuthenticationCredentialIn, PasskeyLoginOptionsOut
from wt.auth import sessions, totp
from wt.auth.admin import create_admin, has_admin, load_admin, use_totp_step
from wt.auth.passkeys import (
    PasskeyError,
    PasskeyNotFoundError,
    begin_authentication,
    finish_authentication,
    has_passkeys,
    rp_id_from_host,
    webauthn_origin,
)
from wt.auth.password import MIN_LENGTH, hash_password, verify_password
from wt.bus import Topic
from wt.context import AppContext
from wt.crypto import SecretKeyError, open_secret, seal_secret

log = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

IDLE_TIMEOUT_SECONDS = int(sessions.MAX_IDLE.total_seconds())


class AuthState(BaseModel):
    setup_required: bool
    logged_in: bool
    has_passkeys: bool = False
    idle_timeout_seconds: int = IDLE_TIMEOUT_SECONDS
    expires_at: datetime | None = None


class AuthSessionOut(AuthState):
    """Returned once on setup finish or login so the browser tab keeps `tab_token` in RAM."""

    tab_token: str


class KeepaliveOut(BaseModel):
    expires_at: datetime
    idle_timeout_seconds: int = IDLE_TIMEOUT_SECONDS


class SetupBeginIn(BaseModel):
    token: str = Field(max_length=200)


class SetupBeginOut(BaseModel):
    totp_secret: str
    otpauth_uri: str
    # An SVG document. Show it in an <img> with a data: URL, not as HTML.
    qr_svg: str


class SetupFinishIn(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(min_length=MIN_LENGTH, max_length=1024)
    totp_code: str = Field(max_length=16)


def _too_many_attempts(retry_after: int) -> HTTPException:
    return HTTPException(
        429,
        "Too many failed attempts. Try again later.",
        headers={"Retry-After": str(retry_after)},
    )


@contextmanager
def auth_attempt(ctx: AppContext) -> Generator[None]:
    """Run one setup or login check at a time. 429 if another check is in progress."""
    with ctx.login_limit.attempt() as acquired:
        if not acquired:
            raise _too_many_attempts(1)
        yield


def check_limit(ctx: AppContext) -> None:
    """While the login limit blocks: 429 with Retry-After."""
    retry_after = ctx.login_limit.retry_after()
    if retry_after is not None:
        raise _too_many_attempts(retry_after)


def check_setup_token(ctx: AppContext, token: str) -> None:
    """Stop if the admin exists (409) or the token is wrong (403, counts as a failure)."""
    check_limit(ctx)
    if has_admin(ctx.engine):
        raise HTTPException(409, "The admin is already set up")
    if not ctx.setup_token.check(token):
        ctx.login_limit.failure()
        raise HTTPException(403, "The setup token is not correct")


def _issue_session(
    ctx: AppContext,
    response: Response,
    wt_browser: str | None,
    *,
    has_keys: bool,
) -> AuthSessionOut:
    """Reuse a valid browser cookie (or create one), clear legacy cookie, and mint a tab token."""
    if wt_browser is not None and sessions.is_valid_browser_token(wt_browser):
        browser_token = wt_browser
    else:
        browser_token = sessions.new_browser_token()
        set_browser_cookie(response, browser_token)
    clear_legacy_cookie(response)
    tab_token, expires = sessions.create_session(ctx.engine, browser_token)
    return AuthSessionOut(
        setup_required=False,
        logged_in=True,
        has_passkeys=has_keys,
        expires_at=expires,
        tab_token=tab_token,
    )


@router.get("/state")
def state(
    request: Request,
    ctx: Ctx,
    wt_browser: BrowserCookie = None,
) -> AuthState:
    tab_token = bearer_token(request.headers.get("authorization"))
    row = (
        sessions.get_valid_session(ctx.engine, wt_browser, tab_token)
        if wt_browser is not None and tab_token is not None
        else None
    )
    return AuthState(
        setup_required=not has_admin(ctx.engine),
        logged_in=row is not None,
        has_passkeys=has_passkeys(
            ctx.engine, rp_id_from_host(request.headers.get("host"))
        ),
        expires_at=row.expires if row is not None else None,
    )


@router.post("/setup/begin")
def setup_begin(body: SetupBeginIn, ctx: Ctx) -> SetupBeginOut:
    """Make a new TOTP secret for the setup. WT keeps it in memory until setup finish."""
    with auth_attempt(ctx):
        check_setup_token(ctx, body.token)
        secret = totp.new_secret()
        ctx.setup_token.pending_secret = secret
        uri = totp.provisioning_uri(secret)
        return SetupBeginOut(
            totp_secret=secret, otpauth_uri=uri, qr_svg=totp.qr_svg(uri)
        )


@router.post("/setup/finish")
def setup_finish(
    body: SetupFinishIn,
    ctx: Ctx,
    response: Response,
    wt_browser: BrowserCookie = None,
) -> AuthSessionOut:
    """Save the admin, end the setup token and log in."""
    with auth_attempt(ctx):
        check_setup_token(ctx, body.token)
        secret = ctx.setup_token.pending_secret
        if secret is None:
            raise HTTPException(400, "Start the setup first")
        step = totp.verify(secret, body.totp_code, last_step=None)
        if step is None:
            ctx.login_limit.failure()
            raise HTTPException(400, "The TOTP code is not correct")

        stored_secret = seal_secret(secret, ctx.env.secret_key)
        if not create_admin(
            ctx.engine, hash_password(body.password), stored_secret, step
        ):
            raise HTTPException(409, "The admin is already set up")
        ctx.setup_token.use()
        ctx.login_limit.success()
        return _issue_session(ctx, response, wt_browser, has_keys=False)


class LoginIn(BaseModel):
    password: str = Field(max_length=1024)
    totp_code: str = Field(max_length=16)


LOGIN_FAILED = "The password or the TOTP code is not correct"
PASSKEY_LOGIN_FAILED = "Passkey login failed. Try again or use password and TOTP."


@router.post("/login")
def login(
    body: LoginIn,
    request: Request,
    ctx: Ctx,
    response: Response,
    wt_browser: BrowserCookie = None,
) -> AuthSessionOut:
    """Log in with the password and a TOTP code. All failures give the same message."""
    with auth_attempt(ctx):
        check_limit(ctx)
        admin = load_admin(ctx.engine)
        if admin is None:
            raise HTTPException(409, "Set up the admin first")

        try:
            totp_secret = open_secret(admin.totp_secret, ctx.env.secret_key)
        except SecretKeyError as error:
            log.error("Cannot open the TOTP secret: %s", error)
            raise HTTPException(
                500, "Cannot read the TOTP secret. Check WT_SECRET_KEY."
            ) from None

        # Check both, so that the time does not show which one failed.
        password_ok = verify_password(admin.password_hash, body.password)
        step = totp.verify(totp_secret, body.totp_code, admin.last_totp_step)
        if not password_ok or step is None or not use_totp_step(ctx.engine, step):
            ctx.login_limit.failure()
            raise HTTPException(401, LOGIN_FAILED)

        ctx.login_limit.success()
        return _issue_session(
            ctx,
            response,
            wt_browser,
            has_keys=has_passkeys(
                ctx.engine, rp_id_from_host(request.headers.get("host"))
            ),
        )


@router.post("/passkey/begin")
def passkey_login_begin(request: Request, ctx: Ctx) -> PasskeyLoginOptionsOut:
    """Create a one-time WebAuthn challenge for passkey login."""
    check_limit(ctx)
    retry_after = ctx.passkey_begin_limit.take()
    if retry_after is not None:
        raise _too_many_attempts(retry_after)
    if not has_admin(ctx.engine):
        raise HTTPException(409, "Set up the admin first")
    try:
        rp_id, expected_origin = webauthn_origin(
            request.headers.get("origin"), request.headers.get("host")
        )
        options = begin_authentication(
            ctx.engine, ctx.passkey_challenges, rp_id, expected_origin
        )
    except PasskeyError as error:
        raise HTTPException(400, str(error)) from None
    return PasskeyLoginOptionsOut.model_validate(options)


@router.post("/passkey/finish")
def passkey_login_finish(
    body: AuthenticationCredentialIn,
    ctx: Ctx,
    response: Response,
    wt_browser: BrowserCookie = None,
) -> AuthSessionOut:
    """Verify a WebAuthn passkey assertion and log in."""
    with auth_attempt(ctx):
        check_limit(ctx)
        if not has_admin(ctx.engine):
            raise HTTPException(409, "Set up the admin first")
        try:
            finish_authentication(
                ctx.engine,
                ctx.passkey_challenges,
                body.model_dump(exclude_none=True),
            )
        except PasskeyNotFoundError:
            ctx.login_limit.failure()
            raise HTTPException(404, "Passkey not found") from None
        except PasskeyError:
            ctx.login_limit.failure()
            raise HTTPException(401, PASSKEY_LOGIN_FAILED) from None

        ctx.login_limit.success()
        return _issue_session(ctx, response, wt_browser, has_keys=True)


@router.post("/keepalive")
def keepalive(
    request: Request,
    ctx: Ctx,
    wt_browser: BrowserCookie = None,
) -> KeepaliveOut:
    """Extend the active tab session on real user input. Returns 401 when expired."""
    tab_token = bearer_token(request.headers.get("authorization"))
    if wt_browser is None or tab_token is None:
        raise HTTPException(401, "Log in first")
    expires = sessions.touch_session(ctx.engine, wt_browser, tab_token)
    if expires is None:
        raise HTTPException(401, "Log in first")
    return KeepaliveOut(expires_at=expires)


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    ctx: Ctx,
    response: Response,
    all: bool = False,
    wt_browser: BrowserCookie = None,
) -> None:
    """Delete the current tab session (or all sessions with ?all=true)."""
    tab_token = bearer_token(request.headers.get("authorization"))
    if wt_browser is not None and tab_token is not None:
        if all:
            if (
                sessions.get_valid_session(ctx.engine, wt_browser, tab_token)
                is not None
            ):
                sessions.delete_all_sessions(ctx.engine)
                ctx.bus.publish(Topic.AUTH, {"token_hash": None})
                clear_browser_cookie(response)
        else:
            token_hash = sessions.delete_session(ctx.engine, wt_browser, tab_token)
            if token_hash is not None:
                ctx.bus.publish(Topic.AUTH, {"token_hash": token_hash})
    clear_legacy_cookie(response)

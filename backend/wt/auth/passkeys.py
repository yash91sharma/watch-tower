"""WebAuthn passkeys: RP ID and origin checks, challenge store, DB queries and ceremonies."""

import json
import re
import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from ipaddress import ip_address
from typing import Any, Literal

from sqlalchemy import Engine, func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select, update
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import (
    base64url_to_bytes,
    bytes_to_base64url,
    parse_authentication_credential_json,
    parse_client_data_json,
    parse_registration_credential_json,
)
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AttestationConveyancePreference,
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from wt import clock
from wt.db.models import Passkey
from wt.net import format_origin, parse_http_url

MAX_PASSKEYS = 20
CHALLENGE_BYTES = 32
CHALLENGE_TTL = timedelta(minutes=5)
MAX_PENDING_CHALLENGES = 16
RP_NAME = "Watch Tower"
ADMIN_USER_NAME = "admin"
ADMIN_DISPLAY_NAME = "Watch Tower Admin"

ChallengeKind = Literal["register", "login"]

_DOMAIN_RE = re.compile(
    r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$"
)


class PasskeyError(ValueError):
    """Invalid WebAuthn origin, challenge or credential."""


class PasskeyNotFoundError(PasskeyError):
    """No saved passkey matches the credential ID."""


class PasskeyLimitError(PasskeyError):
    """The admin already has MAX_PASSKEYS passkeys."""


class PasskeyExistsError(PasskeyError):
    """This passkey is already saved."""


@dataclass(frozen=True)
class PendingChallenge:
    challenge: bytes
    rp_id: str
    origin: str
    expires: datetime


@dataclass(frozen=True)
class PasskeyItem:
    id: int
    credential_id: str
    label: str
    rp_id: str
    backed_up: bool
    created: datetime
    last_used: datetime | None


def _is_ip(host: str) -> bool:
    try:
        ip_address(host)
    except ValueError:
        return False
    return True


def rp_id_from_host(host: str | None) -> str | None:
    """Return the lowercase domain name from an HTTP `Host` header, or `None` if invalid."""
    if not host:
        return None
    parsed = parse_http_url(f"https://{host}")
    if parsed is None or parsed.path or parsed.hostname is None:
        return None
    hostname = parsed.hostname.lower()
    if len(hostname) > 253 or _is_ip(hostname) or not _DOMAIN_RE.fullmatch(hostname):
        return None
    return hostname


def webauthn_origin(origin: str | None, host: str | None) -> tuple[str, str]:
    """Validate `Origin` and `Host` headers and return `(rp_id, expected_origin)`."""
    parsed = parse_http_url(origin or "")
    if parsed is None or parsed.path or parsed.hostname is None:
        raise PasskeyError("Give a valid Origin header.")
    host_parsed = parse_http_url(f"{parsed.scheme}://{host or ''}")
    if host_parsed is None or host_parsed.path:
        raise PasskeyError("Give a valid Host header.")
    expected_origin = format_origin(parsed)
    if expected_origin != format_origin(host_parsed):
        raise PasskeyError("Origin does not match Host.")
    rp_id = rp_id_from_host(parsed.hostname)
    if rp_id is None:
        raise PasskeyError("Passkeys need a domain name, not an IP address.")
    if parsed.scheme != "https" and rp_id != "localhost":
        raise PasskeyError("Passkeys need HTTPS (or localhost).")
    return rp_id, expected_origin


class PasskeyChallenges:
    """In-memory one-time WebAuthn challenges with separate register and login pools."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pools: dict[ChallengeKind, dict[str, PendingChallenge]] = {
            "register": {},
            "login": {},
        }

    def issue(self, kind: ChallengeKind, rp_id: str, origin: str) -> bytes:
        """Create and store a new random challenge for `kind`."""
        now = clock.now()
        challenge = secrets.token_bytes(CHALLENGE_BYTES)
        key = bytes_to_base64url(challenge)
        with self._lock:
            pool = self._pools[kind]
            self._prune(pool, now)
            if len(pool) >= MAX_PENDING_CHALLENGES:
                pool.pop(next(iter(pool)))
            pool[key] = PendingChallenge(
                challenge=challenge,
                rp_id=rp_id,
                origin=origin,
                expires=now + CHALLENGE_TTL,
            )
        return challenge

    def consume(self, kind: ChallengeKind, challenge_b64: str) -> PendingChallenge:
        """Pop and return a valid challenge once, or raise `PasskeyError`."""
        now = clock.now()
        with self._lock:
            pool = self._pools[kind]
            self._prune(pool, now)
            pending = pool.pop(challenge_b64, None)
        if pending is None:
            raise PasskeyError("The passkey challenge expired or is not valid.")
        return pending

    @staticmethod
    def _prune(pool: dict[str, PendingChallenge], now: datetime) -> None:
        expired = [key for key, item in pool.items() if item.expires <= now]
        for key in expired:
            del pool[key]


def _to_item(row: Passkey) -> PasskeyItem:
    assert row.id is not None  # noqa: S101
    return PasskeyItem(
        id=row.id,
        credential_id=row.credential_id,
        label=row.label,
        rp_id=row.rp_id,
        backed_up=row.backed_up,
        created=row.created,
        last_used=row.last_used,
    )


def has_passkeys(engine: Engine, rp_id: str | None) -> bool:
    """True when at least one passkey is saved for `rp_id`."""
    if rp_id is None:
        return False
    with Session(engine) as session:
        row = session.exec(
            select(Passkey.id).where(col(Passkey.rp_id) == rp_id).limit(1)
        ).first()
        return row is not None


def list_passkeys(engine: Engine) -> list[PasskeyItem]:
    """List all saved passkeys, oldest first."""
    with Session(engine) as session:
        rows = session.exec(select(Passkey).order_by(col(Passkey.id))).all()
        return [_to_item(row) for row in rows]


def delete_passkey(engine: Engine, passkey_id: int) -> bool:
    """Delete a passkey by ID. False if it does not exist."""
    with Session(engine) as session:
        row = session.get(Passkey, passkey_id)
        if row is None:
            return False
        session.delete(row)
        session.commit()
        return True


def begin_registration(
    engine: Engine,
    challenges: PasskeyChallenges,
    user_handle: str,
    rp_id: str,
    origin: str,
) -> dict[str, Any]:
    """Create WebAuthn registration options and save a one-time challenge."""
    with Session(engine) as session:
        total = session.exec(select(func.count()).select_from(Passkey)).one()
        if total >= MAX_PASSKEYS:
            raise PasskeyLimitError(f"At most {MAX_PASSKEYS} passkeys can be saved.")
        existing = session.exec(
            select(Passkey).where(col(Passkey.rp_id) == rp_id)
        ).all()

    exclude = [
        PublicKeyCredentialDescriptor(
            id=base64url_to_bytes(row.credential_id),
            transports=[AuthenticatorTransport(item) for item in row.transports],
        )
        for row in existing
    ]
    challenge = challenges.issue("register", rp_id, origin)
    options = generate_registration_options(
        rp_id=rp_id,
        rp_name=RP_NAME,
        user_name=ADMIN_USER_NAME,
        user_id=base64url_to_bytes(user_handle),
        user_display_name=ADMIN_DISPLAY_NAME,
        challenge=challenge,
        attestation=AttestationConveyancePreference.NONE,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            require_resident_key=True,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=exclude,
    )
    return json.loads(options_to_json(options))


def finish_registration(
    engine: Engine,
    challenges: PasskeyChallenges,
    credential: dict[str, Any],
    label: str,
) -> PasskeyItem:
    """Verify a WebAuthn registration response and save the passkey."""
    try:
        parsed = parse_registration_credential_json(credential)
        client_data = parse_client_data_json(parsed.response.client_data_json)
    except WebAuthnException as error:
        raise PasskeyError("Invalid passkey registration payload.") from error

    raw_id_b64 = bytes_to_base64url(parsed.raw_id)
    if parsed.id != raw_id_b64:
        raise PasskeyError("Credential ID does not match rawId.")

    pending = challenges.consume("register", bytes_to_base64url(client_data.challenge))
    try:
        verified = verify_registration_response(
            credential=parsed,
            expected_challenge=pending.challenge,
            expected_rp_id=pending.rp_id,
            expected_origin=pending.origin,
            require_user_verification=True,
        )
    except WebAuthnException as error:
        raise PasskeyError("Passkey registration check failed.") from error

    transports = [item.value for item in (parsed.response.transports or [])]
    row = Passkey(
        credential_id=bytes_to_base64url(verified.credential_id),
        public_key=bytes_to_base64url(verified.credential_public_key),
        sign_count=verified.sign_count,
        rp_id=pending.rp_id,
        transports=transports,
        backed_up=verified.credential_backed_up,
        label=label,
        created=clock.now(),
    )
    try:
        with Session(engine) as session:
            total = session.exec(select(func.count()).select_from(Passkey)).one()
            if total >= MAX_PASSKEYS:
                raise PasskeyLimitError(
                    f"At most {MAX_PASSKEYS} passkeys can be saved."
                )
            session.add(row)
            session.commit()
            session.refresh(row)
            return _to_item(row)
    except IntegrityError:
        raise PasskeyExistsError("This passkey is already saved.") from None


def begin_authentication(
    engine: Engine,
    challenges: PasskeyChallenges,
    rp_id: str,
    origin: str,
) -> dict[str, Any]:
    """Create WebAuthn login options and save a one-time challenge."""
    if not has_passkeys(engine, rp_id):
        raise PasskeyError("No passkey is set up for this host.")
    challenge = challenges.issue("login", rp_id, origin)
    options = generate_authentication_options(
        rp_id=rp_id,
        challenge=challenge,
        allow_credentials=[],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    return json.loads(options_to_json(options))


def _save_login_use(
    engine: Engine,
    passkey_id: int,
    old_sign_count: int,
    new_sign_count: int,
    backed_up: bool,
) -> bool:
    """Save the updated counter and `last_used` time atomically."""
    condition = (
        col(Passkey.sign_count) < new_sign_count
        if old_sign_count > 0
        else col(Passkey.sign_count) == 0
    )
    statement = (
        update(Passkey)
        .where(col(Passkey.id) == passkey_id, condition)
        .values(
            sign_count=new_sign_count,
            backed_up=backed_up,
            last_used=clock.now(),
        )
    )
    with Session(engine) as session:
        result = session.exec(statement)
        session.commit()
    return result.rowcount == 1


def finish_authentication(
    engine: Engine,
    challenges: PasskeyChallenges,
    credential: dict[str, Any],
) -> None:
    """Verify a WebAuthn assertion and update `sign_count` and `last_used`."""
    try:
        parsed = parse_authentication_credential_json(credential)
        client_data = parse_client_data_json(parsed.response.client_data_json)
    except WebAuthnException as error:
        raise PasskeyError("Invalid passkey login payload.") from error

    raw_id_b64 = bytes_to_base64url(parsed.raw_id)
    if parsed.id != raw_id_b64:
        raise PasskeyError("Credential ID does not match rawId.")

    pending = challenges.consume("login", bytes_to_base64url(client_data.challenge))
    with Session(engine) as session:
        row = session.exec(
            select(Passkey).where(
                col(Passkey.credential_id) == raw_id_b64,
                col(Passkey.rp_id) == pending.rp_id,
            )
        ).first()

    if row is None or row.id is None:
        raise PasskeyNotFoundError("Passkey not found.")

    try:
        verified = verify_authentication_response(
            credential=parsed,
            expected_challenge=pending.challenge,
            expected_rp_id=row.rp_id,
            expected_origin=pending.origin,
            credential_public_key=base64url_to_bytes(row.public_key),
            credential_current_sign_count=row.sign_count,
            require_user_verification=True,
        )
    except WebAuthnException as error:
        raise PasskeyError("Passkey login check failed.") from error

    if not _save_login_use(
        engine,
        row.id,
        row.sign_count,
        verified.new_sign_count,
        verified.credential_backed_up,
    ):
        raise PasskeyError("Passkey counter check failed.")

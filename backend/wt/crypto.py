"""Fernet encryption at rest for DB values protected by WT_SECRET_KEY."""

import base64
import hashlib
import logging
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr
from sqlalchemy import Engine
from sqlmodel import Session, select

from wt.db.models import ADMIN_ID, Admin, PushSubscription, Setting
from wt.notify.webpush import VAPID_SETTING_KEY, VapidKeys

log = logging.getLogger(__name__)

LEGACY_ENCRYPTED_PREFIX = "enc:v1:"
ENCRYPTED_PREFIX = "enc:v2:"
MIN_SECRET_KEY_LENGTH = 32
KEYGEN_CMD = "openssl rand -base64 32"
_SCRYPT_SALT = b"wt-secret-key-v2"


class SecretKeyError(Exception):
    """A stored secret cannot be decrypted with WT_SECRET_KEY."""


def _fernet_v1(raw_key: str) -> Fernet:
    digest = hashlib.sha256(raw_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


@lru_cache(maxsize=8)
def _fernet_v2(raw_key: str) -> Fernet:
    digest = hashlib.scrypt(
        raw_key.encode(), salt=_SCRYPT_SALT, n=2**14, r=8, p=1, dklen=32
    )
    return Fernet(base64.urlsafe_b64encode(digest))


def seal_secret(secret: str, key: SecretStr | None) -> str:
    """Encrypt `secret` for DB storage when `key` is set, else return it unchanged."""
    if key is None:
        return secret
    token = _fernet_v2(key.get_secret_value()).encrypt(secret.encode()).decode()
    return f"{ENCRYPTED_PREFIX}{token}"


def open_secret(stored: str, key: SecretStr | None) -> str:
    """Decrypt an `enc:v2:` or legacy `enc:v1:` value. Plaintext values pass through."""
    if stored.startswith(ENCRYPTED_PREFIX):
        fernet_fn = _fernet_v2
        prefix = ENCRYPTED_PREFIX
    elif stored.startswith(LEGACY_ENCRYPTED_PREFIX):
        fernet_fn = _fernet_v1
        prefix = LEGACY_ENCRYPTED_PREFIX
    else:
        return stored
    if key is None:
        raise SecretKeyError("WT_SECRET_KEY is required to read the stored secret")
    token = stored.removeprefix(prefix).encode()
    try:
        return fernet_fn(key.get_secret_value()).decrypt(token).decode()
    except InvalidToken:
        raise SecretKeyError("WT_SECRET_KEY cannot decrypt the stored secret") from None


def _reseal_value(stored: str, key: SecretStr) -> str | None:
    if stored.startswith(ENCRYPTED_PREFIX):
        return None
    return seal_secret(open_secret(stored, key), key)


def reseal_secrets(engine: Engine, key: SecretStr | None) -> int:
    """Upgrade plaintext or `enc:v1:` secrets in `wt.db` to `enc:v2:` at startup."""
    if key is None:
        log.warning(
            "WT_SECRET_KEY is not set. TOTP and Web Push secrets stay in plaintext in "
            "wt.db. Generate a key with: %s",
            KEYGEN_CMD,
        )
        return 0

    updated = 0
    try:
        with Session(engine) as session:
            admin = session.get(Admin, ADMIN_ID)
            if admin is not None:
                sealed = _reseal_value(admin.totp_secret, key)
                if sealed is not None:
                    admin.totp_secret = sealed
                    session.add(admin)
                    updated += 1

            vapid = session.get(Setting, VAPID_SETTING_KEY)
            if vapid is not None:
                stored = VapidKeys.model_validate(vapid.value)
                sealed = _reseal_value(stored.private_key, key)
                if sealed is not None:
                    vapid.value = stored.model_copy(
                        update={"private_key": sealed}
                    ).model_dump()
                    session.add(vapid)
                    updated += 1

            for sub in session.exec(select(PushSubscription)).all():
                changed = False
                for field in ("endpoint", "p256dh", "auth"):
                    sealed = _reseal_value(getattr(sub, field), key)
                    if sealed is not None:
                        setattr(sub, field, sealed)
                        changed = True
                if changed:
                    session.add(sub)
                    updated += 1

            if updated:
                session.commit()
    except SecretKeyError as error:
        log.error("Cannot re-seal stored secrets: %s. Check WT_SECRET_KEY.", error)
        return 0
    return updated

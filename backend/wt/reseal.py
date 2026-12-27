"""Startup upgrade of the secrets in `wt.db` to the newest encryption (see wt.crypto)."""

import logging

from pydantic import SecretStr
from sqlalchemy import Engine
from sqlmodel import Session, select

from wt.crypto import (
    ENCRYPTED_PREFIX,
    KEYGEN_CMD,
    SecretKeyError,
    open_secret,
    seal_secret,
)
from wt.db.models import ADMIN_ID, Admin, PushSubscription, Setting
from wt.notify.webpush import VAPID_SETTING_KEY, VapidKeys

log = logging.getLogger(__name__)


def reseal_secrets(engine: Engine, key: SecretStr | None) -> int:
    """Encrypt each secret that is plaintext, `enc:v1:` or `enc:v2:` again as `enc:v3:`.

    Return the number of changed rows. With no key, or a wrong key, nothing changes.
    """
    if key is None:
        log.warning(
            "WT_SECRET_KEY is not set. TOTP and Web Push secrets stay in plaintext in "
            "wt.db. Generate a key with: %s",
            KEYGEN_CMD,
        )
        return 0
    try:
        # No autoflush: the changed rows stay in `session.dirty` until the commit.
        with Session(engine, autoflush=False) as session:
            _reseal_admin(session, key)
            _reseal_vapid(session, key)
            for subscription in session.exec(select(PushSubscription)):
                _reseal_subscription(subscription, key)
            updated = sum(session.is_modified(row) for row in session.dirty)
            session.commit()
    except SecretKeyError as error:
        log.error("Cannot re-seal stored secrets: %s. Check WT_SECRET_KEY.", error)
        return 0
    return updated


def _reseal(stored: str, key: SecretStr) -> str:
    """`stored` as `enc:v3:`. A value that is `enc:v3:` does not change."""
    if stored.startswith(ENCRYPTED_PREFIX):
        return stored
    return seal_secret(open_secret(stored, key), key)


def _reseal_admin(session: Session, key: SecretStr) -> None:
    admin = session.get(Admin, ADMIN_ID)
    if admin is not None:
        admin.totp_secret = _reseal(admin.totp_secret, key)


def _reseal_vapid(session: Session, key: SecretStr) -> None:
    row = session.get(Setting, VAPID_SETTING_KEY)
    if row is not None:
        keys = VapidKeys.model_validate(row.value)
        private_key = _reseal(keys.private_key, key)
        row.value = keys.model_copy(update={"private_key": private_key}).model_dump()


def _reseal_subscription(row: PushSubscription, key: SecretStr) -> None:
    row.endpoint = _reseal(row.endpoint, key)
    row.p256dh = _reseal(row.p256dh, key)
    row.auth = _reseal(row.auth, key)

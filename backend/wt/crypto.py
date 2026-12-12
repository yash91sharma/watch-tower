"""AES-256-GCM encryption at rest for DB values protected by WT_SECRET_KEY.

New values use `enc:v3:` (Argon2id key derivation + AES-256-GCM with a random 96-bit
nonce and version-bound AAD). Legacy `enc:v2:` and `enc:v1:` Fernet values stay readable
and are upgraded to `enc:v3:` at startup.
"""

import base64
import hashlib
import logging
import os
from collections.abc import Callable
from functools import lru_cache

from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr
from sqlalchemy import Engine
from sqlmodel import Session, select

log = logging.getLogger(__name__)

LEGACY_V1_PREFIX = "enc:v1:"
LEGACY_V2_PREFIX = "enc:v2:"
ENCRYPTED_PREFIX = "enc:v3:"
MIN_SECRET_KEY_LENGTH = 32
KEYGEN_CMD = "openssl rand -base64 32"
_V2_SCRYPT_SALT = b"wt-secret-key-v2"
_V3_SALT = b"wt-secret-key-v3"
_V3_AAD = b"enc:v3"
_NONCE_BYTES = 12
_TAG_BYTES = 16


class SecretKeyError(Exception):
    """A stored secret cannot be decrypted with WT_SECRET_KEY."""


def _fernet_v1(raw_key: str) -> Fernet:
    digest = hashlib.sha256(raw_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


@lru_cache(maxsize=8)
def _fernet_v2(raw_key: str) -> Fernet:
    digest = hashlib.scrypt(
        raw_key.encode(), salt=_V2_SCRYPT_SALT, n=2**14, r=8, p=1, dklen=32
    )
    return Fernet(base64.urlsafe_b64encode(digest))


@lru_cache(maxsize=8)
def _aesgcm_v3(raw_key: str) -> AESGCM:
    digest = hash_secret_raw(
        secret=raw_key.encode(),
        salt=_V3_SALT,
        time_cost=3,
        memory_cost=64 * 1024,
        parallelism=1,
        hash_len=32,
        type=Type.ID,
    )
    return AESGCM(digest)


def _open_v1(token: str, raw_key: str) -> str:
    return _fernet_v1(raw_key).decrypt(token.encode()).decode()


def _open_v2(token: str, raw_key: str) -> str:
    return _fernet_v2(raw_key).decrypt(token.encode()).decode()


def _open_v3(token: str, raw_key: str) -> str:
    blob = base64.b64decode(token, altchars=b"-_", validate=True)
    if len(blob) < _NONCE_BYTES + _TAG_BYTES:
        raise ValueError("Truncated ciphertext")
    nonce, ciphertext = blob[:_NONCE_BYTES], blob[_NONCE_BYTES:]
    return _aesgcm_v3(raw_key).decrypt(nonce, ciphertext, _V3_AAD).decode()


_DECODERS: tuple[tuple[str, Callable[[str, str], str]], ...] = (
    (ENCRYPTED_PREFIX, _open_v3),
    (LEGACY_V2_PREFIX, _open_v2),
    (LEGACY_V1_PREFIX, _open_v1),
)


def seal_secret(secret: str, key: SecretStr | None) -> str:
    """Encrypt `secret` for DB storage when `key` is set, else return it unchanged."""
    if key is None:
        return secret
    nonce = os.urandom(_NONCE_BYTES)
    ciphertext = _aesgcm_v3(key.get_secret_value()).encrypt(
        nonce, secret.encode(), _V3_AAD
    )
    token = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
    return f"{ENCRYPTED_PREFIX}{token}"


def open_secret(stored: str, key: SecretStr | None) -> str:
    """Decrypt an `enc:v3:` or legacy `enc:v2:` / `enc:v1:` value. Plaintext passes through."""
    for prefix, decoder in _DECODERS:
        if stored.startswith(prefix):
            if key is None:
                raise SecretKeyError(
                    "WT_SECRET_KEY is required to read the stored secret"
                )
            try:
                return decoder(stored.removeprefix(prefix), key.get_secret_value())
            except InvalidToken, InvalidTag, ValueError:
                raise SecretKeyError(
                    "WT_SECRET_KEY cannot decrypt the stored secret"
                ) from None
    return stored


def _reseal_value(stored: str, key: SecretStr) -> str | None:
    if stored.startswith(ENCRYPTED_PREFIX):
        return None
    return seal_secret(open_secret(stored, key), key)


def reseal_secrets(engine: Engine, key: SecretStr | None) -> int:
    """Upgrade plaintext, `enc:v1:` or `enc:v2:` secrets in `wt.db` to `enc:v3:` at startup."""
    if key is None:
        log.warning(
            "WT_SECRET_KEY is not set. TOTP and Web Push secrets stay in plaintext in "
            "wt.db. Generate a key with: %s",
            KEYGEN_CMD,
        )
        return 0

    from wt.db.models import ADMIN_ID, Admin, PushSubscription, Setting
    from wt.notify.webpush import VAPID_SETTING_KEY, VapidKeys

    updated = 0
    try:
        with Session(engine) as session:
            admin = session.get(Admin, ADMIN_ID)
            if admin is not None:
                sealed = _reseal_value(admin.totp_secret, key)
                if sealed is not None:
                    admin.totp_secret = sealed
                    updated += 1

            vapid = session.get(Setting, VAPID_SETTING_KEY)
            if vapid is not None:
                stored = VapidKeys.model_validate(vapid.value)
                sealed = _reseal_value(stored.private_key, key)
                if sealed is not None:
                    vapid.value = stored.model_copy(
                        update={"private_key": sealed}
                    ).model_dump()
                    updated += 1

            for sub in session.exec(select(PushSubscription)).all():
                changed = False
                for field in ("endpoint", "p256dh", "auth"):
                    sealed = _reseal_value(getattr(sub, field), key)
                    if sealed is not None:
                        setattr(sub, field, sealed)
                        changed = True
                if changed:
                    updated += 1

            if updated:
                session.commit()
    except SecretKeyError as error:
        log.error("Cannot re-seal stored secrets: %s. Check WT_SECRET_KEY.", error)
        return 0
    return updated

"""TOTP (RFC 6238): 30 s step, 6 digits, a window of one step before and after now.

pyotp `verify` gives only a bool. WT needs the matched step to stop a replay, so
`verify` checks each step in the window itself.
"""

import base64
import hashlib
import hmac
import io
from datetime import timedelta

import pyotp
import segno
from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr
from pyotp.totp import TOTP

from wt import clock

ISSUER = "Watch Tower"
STEP = timedelta(seconds=30)
DIGITS = 6
ENCRYPTED_PREFIX = "enc:v1:"


class TotpKeyError(Exception):
    """The stored TOTP secret cannot be decrypted with WT_SECRET_KEY."""


def _fernet(key: SecretStr) -> Fernet:
    digest = hashlib.sha256(key.get_secret_value().encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def seal_secret(secret: str, key: SecretStr | None) -> str:
    """Encrypt `secret` for DB storage when `key` is set, else return it unchanged."""
    if key is None:
        return secret
    token = _fernet(key).encrypt(secret.encode()).decode()
    return f"{ENCRYPTED_PREFIX}{token}"


def open_secret(stored: str, key: SecretStr | None) -> str:
    """Decrypt an encrypted TOTP secret. Legacy plaintext values pass through unchanged."""
    if not stored.startswith(ENCRYPTED_PREFIX):
        return stored
    if key is None:
        raise TotpKeyError("WT_SECRET_KEY is required to read the TOTP secret")
    token = stored.removeprefix(ENCRYPTED_PREFIX).encode()
    try:
        return _fernet(key).decrypt(token).decode()
    except InvalidToken:
        raise TotpKeyError("WT_SECRET_KEY cannot decrypt the TOTP secret") from None


def new_secret() -> str:
    """A new random base32 secret (160 bits)."""
    return pyotp.random_base32()


def provisioning_uri(secret: str, name: str = "admin") -> str:
    """The otpauth:// URI for an authenticator app (QR code)."""
    totp = TOTP(secret)
    return totp.provisioning_uri(name=name, issuer_name=ISSUER)


def verify(secret: str, code: str, last_step: int | None) -> int | None:
    """Give the step of the code, or None if it fails.

    A step that is the same as or older than `last_step` fails (replay).
    """
    code = code.replace(" ", "")
    if len(code) != DIGITS or not (code.isascii() and code.isdigit()):
        return None
    totp = TOTP(secret)
    now_step = int(clock.now().timestamp()) // int(STEP.total_seconds())
    for step in (now_step - 1, now_step, now_step + 1):
        if last_step is not None and step <= last_step:
            continue
        expected = totp.at(step * int(STEP.total_seconds()))
        if hmac.compare_digest(expected, code):
            return step
    return None


def qr_svg(uri: str) -> str:
    """The QR code of `uri` as an SVG document, with the SVG namespace.

    The UI shows it in an <img>, and browsers render an SVG image only with the namespace.
    (segno `svg_inline` leaves it out.)
    """
    buffer = io.BytesIO()
    segno.make(uri, error="m").save(
        buffer, kind="svg", scale=5, border=2, xmldecl=False, nl=False
    )
    return buffer.getvalue().decode()

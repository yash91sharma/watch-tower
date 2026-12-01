"""Tests for wt.auth.totp."""

from urllib.parse import parse_qs, urlparse

import pytest
from pydantic import SecretStr
from pyotp.totp import TOTP

from wt.auth import totp
from wt.clock import FakeClock


def code_at(secret: str, clock: FakeClock, steps: int) -> str:
    return TOTP(secret).at(clock.now() + steps * totp.STEP)


def current_step(clock: FakeClock) -> int:
    return int(clock.now().timestamp()) // 30


def test_new_secret_is_base32_and_random() -> None:
    first, second = totp.new_secret(), totp.new_secret()

    assert first != second
    assert len(first) >= 32
    TOTP(first).now()


def test_provisioning_uri_has_the_issuer() -> None:
    uri = totp.provisioning_uri("JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP")

    parsed = urlparse(uri)
    query = parse_qs(parsed.query)
    assert parsed.scheme == "otpauth"
    assert parsed.netloc == "totp"
    assert query["issuer"] == ["Watch Tower"]
    assert query["secret"] == ["JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"]


@pytest.mark.parametrize("steps", [-1, 0, 1])
def test_codes_in_the_window_pass_and_give_the_step(
    clock: FakeClock, steps: int
) -> None:
    secret = totp.new_secret()

    step = totp.verify(secret, code_at(secret, clock, steps), last_step=None)

    assert step == current_step(clock) + steps


@pytest.mark.parametrize("steps", [-2, 2])
def test_codes_outside_the_window_fail(clock: FakeClock, steps: int) -> None:
    secret = totp.new_secret()

    assert totp.verify(secret, code_at(secret, clock, steps), last_step=None) is None


def test_the_same_code_twice_fails(clock: FakeClock) -> None:
    secret = totp.new_secret()
    code = code_at(secret, clock, 0)

    step = totp.verify(secret, code, last_step=None)

    assert step is not None
    assert totp.verify(secret, code, last_step=step) is None


def test_an_older_step_than_the_last_fails(clock: FakeClock) -> None:
    secret = totp.new_secret()

    late = totp.verify(secret, code_at(secret, clock, 1), last_step=None)

    assert totp.verify(secret, code_at(secret, clock, 0), last_step=late) is None


@pytest.mark.parametrize("code", ["", "12345", "1234567", "abcdef", "١٢٣٤٥٦"])
def test_bad_code_format_fails(clock: FakeClock, code: str) -> None:
    assert totp.verify(totp.new_secret(), code, last_step=None) is None


def test_spaces_in_the_code_are_ignored(clock: FakeClock) -> None:
    secret = totp.new_secret()
    code = code_at(secret, clock, 0)

    assert totp.verify(
        secret, f" {code[:3]} {code[3:]} ", last_step=None
    ) == current_step(clock)


def test_qr_svg_is_a_standalone_svg_document() -> None:
    # The UI shows it in <img src="data:image/svg+xml,...">. Browsers render that only
    # with the SVG namespace.
    svg = totp.qr_svg(totp.provisioning_uri("JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"))

    assert svg.startswith("<svg")
    assert 'xmlns="http://www.w3.org/2000/svg"' in svg


def test_seal_and_open_secret_with_and_without_key() -> None:
    raw = totp.new_secret()
    key = SecretStr("my-backup-encryption-key")

    assert totp.seal_secret(raw, None) == raw
    assert totp.open_secret(raw, None) == raw
    assert totp.open_secret(raw, key) == raw

    sealed = totp.seal_secret(raw, key)
    assert sealed.startswith(totp.ENCRYPTED_PREFIX)
    assert raw not in sealed
    assert totp.open_secret(sealed, key) == raw


def test_open_encrypted_secret_with_missing_or_wrong_key_fails() -> None:
    sealed = totp.seal_secret(totp.new_secret(), SecretStr("right-key"))

    with pytest.raises(totp.TotpKeyError):
        totp.open_secret(sealed, None)
    with pytest.raises(totp.TotpKeyError):
        totp.open_secret(sealed, SecretStr("wrong-key"))

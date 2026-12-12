"""Tests for wt.auth.password."""

import pytest
from argon2 import PasswordHasher, Type

from wt.auth.password import (
    MIN_LENGTH,
    hash_password,
    needs_rehash,
    verify_password,
)

GOOD = "correct horse battery"


def test_hash_uses_argon2id_with_strong_params() -> None:
    hashed = hash_password(GOOD)

    assert hashed.startswith("$argon2id$v=19$m=65536,t=3,p=1$")
    assert GOOD not in hashed
    assert needs_rehash(hashed) is False


def test_needs_rehash_detects_legacy_params() -> None:
    legacy = PasswordHasher(
        time_cost=2, memory_cost=19 * 1024, parallelism=1, type=Type.ID
    ).hash(GOOD)

    assert verify_password(legacy, GOOD) is True
    assert needs_rehash(legacy) is True


def test_same_password_gives_a_new_salt() -> None:
    assert hash_password(GOOD) != hash_password(GOOD)


def test_good_password_verifies() -> None:
    assert verify_password(hash_password(GOOD), GOOD) is True


def test_bad_password_fails() -> None:
    assert verify_password(hash_password(GOOD), GOOD + "x") is False


def test_bad_hash_fails() -> None:
    assert verify_password("not a hash", GOOD) is False


def test_short_password_is_rejected() -> None:
    with pytest.raises(ValueError, match="12 or more characters"):
        hash_password("x" * (MIN_LENGTH - 1))


def test_password_of_min_length_is_accepted() -> None:
    assert verify_password(hash_password("x" * MIN_LENGTH), "x" * MIN_LENGTH)

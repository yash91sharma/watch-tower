"""Password hash with Argon2id. Params: 64 MiB, 3 iterations, 1 lane."""

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError

MIN_LENGTH = 12

_hasher = PasswordHasher(
    time_cost=3, memory_cost=64 * 1024, parallelism=1, type=Type.ID
)


def hash_password(password: str) -> str:
    """Give the Argon2id hash. The hash has the salt and the params."""
    if len(password) < MIN_LENGTH:
        raise ValueError(f"The password must have {MIN_LENGTH} or more characters")
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """True if `password` matches the hash."""
    try:
        return _hasher.verify(password_hash, password)
    except VerificationError, InvalidHashError:
        return False


def needs_rehash(password_hash: str) -> bool:
    """True if `password_hash` uses older Argon2id parameters."""
    return _hasher.check_needs_rehash(password_hash)

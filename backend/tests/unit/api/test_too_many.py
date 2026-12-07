"""Tests for the shared 429 error of the login and push limits."""

from wt.api.errors import too_many_attempts


def test_too_many_attempts_gives_429_with_retry_after() -> None:
    error = too_many_attempts(7)

    assert error.status_code == 429
    assert error.detail == "Too many failed attempts. Try again later."
    assert error.headers == {"Retry-After": "7"}

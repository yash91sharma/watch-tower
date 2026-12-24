"""Unit tests for the error types: the masking of error lines and failed requests."""

import pytest

from wt.logs.error_types import MAX_TEXT_CHARS, error_text, request_text, type_key


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("connect to 10.0.0.5:5432 refused", "connect to <ip>:<num> refused"),
        ("ERROR: job 42 failed after 3.5 s", "ERROR: job <num> failed after <num> s"),
        (
            "2026-12-23 07:00:00,123 ERROR user bob@example.com not found",
            "<num>-<num>-<num> <num>:<num>:<num>,<num> ERROR user <email> not found",
        ),
        (
            "asset 3f2b8c1e-9a4d-4e2f-8b1c-2d3e4f5a6b7c missing",
            "asset <id> missing",
        ),
        ("container 4f2a9c8e1b7d3a6f not found", "container <id> not found"),
        ("token abcDEF1234567890xyz rejected", "token <id> rejected"),
        ('KeyError: "photo_size" in "thumbs"', "KeyError: <str> in <str>"),
        ("can't open 'a.txt'", "can't open <str>"),
        # Words with digits stay: they are names, not values.
        ("http2 stream reset on user42", "http2 stream reset on user42"),
        ("password=hunter2 is wrong", "password=[REDACTED] is wrong"),
        (
            "Authorization: Bearer abc.def.ghi denied",
            "Authorization: Bearer [REDACTED] denied",
        ),
        ("\x1b[31mERROR\x1b[0m   db   down  ", "ERROR db down"),
    ],
)
def test_error_text(line: str, expected: str) -> None:
    assert error_text(line) == expected


def test_lines_with_other_values_give_the_same_type() -> None:
    first = error_text("timeout after 30 s on 10.0.0.1")
    second = error_text("timeout after 31 s on 10.0.0.2")

    assert first == second
    assert type_key(first) == type_key(second)
    assert len(type_key(first)) == 64


def test_a_long_text_is_cut() -> None:
    assert len(error_text("x" * 1000)) == MAX_TEXT_CHARS


@pytest.mark.parametrize(
    ("method", "path", "status", "expected"),
    [
        (
            "GET",
            "/api/assets/3f2b8c1e-9a4d-4e2f-8b1c-2d3e4f5a6b7c/thumbnail?key=secret",
            502,
            "GET /api/assets/<id>/thumbnail → 502",
        ),
        ("POST", "/api/users/42", 500, "POST /api/users/<num> → 500"),
        ("GET", "/", 503, "GET / → 503"),
    ],
)
def test_request_text(method: str, path: str, status: int, expected: str) -> None:
    assert request_text(method, path, status) == expected

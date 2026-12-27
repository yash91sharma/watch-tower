"""Unit tests for the error types: the grouping of error lines and failed requests."""

import json
import time

import pytest

from wt.logs.error_types import (
    MAX_LINE_CHARS,
    MAX_TEXT_CHARS,
    error_text,
    request_text,
    type_key,
)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("connect to 10.0.0.5:5432 refused", "connect to <*> refused"),
        ("ERROR: job 42 failed after 3.5 s", "ERROR: job <*> failed after <*> s"),
        ("ERROR timeout after 1162ms", "ERROR timeout after <*>"),
        (
            "asset 3f2b8c1e-9a4d-4e2f-8b1c-2d3e4f5a6b7c missing",
            "asset <*> missing",
        ),
        ("container 0396fa07 not found", "container <*> not found"),
        ("cannot open /data/img0.jpg", "cannot open /data/<*>"),
        ("user bob@example.com not found", "user <email> not found"),
        # Text in quotes stays: it often tells what failed.
        ('KeyError: "photo_size" in "thumbs"', 'KeyError: "photo_size" in "thumbs"'),
        ("can't open 'a1.txt'", "can't open '<*>'"),
        # WT does not look for secrets in the logs.
        ("password=hunter is wrong", "password=hunter is wrong"),
        ("ERROR   db   down  ", "ERROR db down"),
        # No word has a digit, or all words have one.
        ("ERROR", "ERROR"),
        ("2026-12-23 07:00:00", "<*>"),
    ],
)
def test_error_text(line: str, expected: str) -> None:
    assert error_text(line) == expected


@pytest.mark.parametrize(
    "start",
    [
        "2026-12-23T07:00:00.123Z ",
        "2026-12-23 07:00:00,123 ",
        "2026/12/23 07:00:00 ",
        "[2026-12-23 07:00:00] ",
        "[2026-12-23T07:00:00+01:00]  ",
    ],
)
def test_the_time_at_the_start_is_removed(start: str) -> None:
    assert error_text(f"{start}ERROR db down") == "ERROR db down"


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"level": "error", "time": 1, "msg": "db down"}, "db down"),
        ({"severity": "ERROR", "message": "job 42 failed"}, "job <*> failed"),
        (
            {"msg": "query failed", "err": "timeout after 5 s"},
            "query failed: timeout after <*> s",
        ),
        # Pino: the error is an object.
        (
            {"msg": "query failed", "err": {"message": "db down", "stack": "x"}},
            "query failed: db down",
        ),
        ({"level": "error", "error": "disk full"}, "disk full"),
        # A JSON text can have terminal codes in its values.
        ({"level": "error", "msg": "\x1b[31mdb down\x1b[0m"}, "db down"),
        ({"level": "error", "msg": "db down\nretry"}, "db down retry"),
        # The same text two times shows once.
        ({"msg": "db down", "err": {"message": "db down"}}, "db down"),
    ],
)
def test_a_json_line_gives_its_message(
    fields: dict[str, object], expected: str
) -> None:
    assert error_text(json.dumps(fields)) == expected


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ('{"level": "error", "code": 7}', '{"level": "error", "code": <*>}'),
        (
            '{"level": "error", "msg": " ", "err": null}',
            '{"level": "error", "msg": " ", "err": null}',
        ),
        ("{not json} failed", "{not json} failed"),
    ],
)
def test_a_json_line_with_no_message_gives_the_line(line: str, expected: str) -> None:
    assert error_text(line) == expected


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (
            'time="2026-12-23T07:00:00Z" level=error msg="cannot connect" err="refused by 10.0.0.1"',
            "cannot connect: refused by <*>",
        ),
        ("level=error msg=stopped", "stopped"),
        (r'level=error msg="open \"a\" failed"', 'open "a" failed'),
        # Not a logfmt line: all of its text stays.
        ('ERROR start failed msg="x"', 'ERROR start failed msg="x"'),
        ("level=error db down", "level=error db down"),
    ],
)
def test_a_logfmt_line_gives_its_message(line: str, expected: str) -> None:
    assert error_text(line) == expected


def test_lines_with_other_values_give_the_same_type() -> None:
    first = error_text("2026-12-23T07:00:00.123Z ERROR timeout after 30ms on 10.0.0.1")
    second = error_text("2026-12-24T08:01:02.456Z ERROR timeout after 9ms on 10.0.0.2")

    assert first == second
    assert type_key(first) == type_key(second)
    assert len(type_key(first)) == 64


def test_other_json_errors_give_other_types() -> None:
    first = error_text('{"level":"error","msg":"db down"}')
    second = error_text('{"level":"error","msg":"disk full"}')

    assert first != second


def test_an_unusual_json_line_does_not_stop_wt() -> None:
    # Half of a surrogate pair: UTF-8 and the database cannot save it.
    text = error_text(r'{"level": "error", "msg": "bad \ud83d text"}')
    assert text == "bad ? text"
    assert type_key(text)
    # Too deep for the JSON parser.
    deep = '{"msg": ' + "[" * 100_000
    assert error_text(deep) == deep[:MAX_TEXT_CHARS]


def test_a_long_text_is_cut() -> None:
    assert len(error_text("x" * 1000)) == MAX_TEXT_CHARS
    # WT does not look at the text after the first part of a long line.
    assert error_text("ab1" * MAX_LINE_CHARS) == "<*>"


@pytest.mark.parametrize(
    "unit", ["ab12", "ab", "a-", "a.", "a+", "1.", "'a ", "token=", "a=", " ", "<*> "]
)
def test_a_long_line_is_fast(unit: str) -> None:
    """One long line must not stop WT. The old patterns used 5 s for 16,000 characters."""
    value = (unit * 16_000)[:16_000]
    start = time.perf_counter()

    error_text(f"ERROR {value}")
    error_text(f"level=error msg={value}")
    request_text("GET", f"/{value}", 502)

    assert time.perf_counter() - start < 1


@pytest.mark.parametrize(
    ("method", "path", "status", "expected"),
    [
        (
            "GET",
            "/api/assets/3f2b8c1e-9a4d-4e2f-8b1c-2d3e4f5a6b7c/thumbnail?key=secret",
            502,
            "GET /api/assets/<*>/thumbnail → 502",
        ),
        ("POST", "/api/users/42", 500, "POST /api/users/<*> → 500"),
        # Each part of the path stays.
        ("GET", "/files/2026/12/a", 500, "GET /files/<*>/<*>/a → 500"),
        ("GET", "/", 503, "GET / → 503"),
    ],
)
def test_request_text(method: str, path: str, status: int, expected: str) -> None:
    assert request_text(method, path, status) == expected

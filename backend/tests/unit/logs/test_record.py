"""Unit tests for the log records: lines of many apps to time, level, message and fields."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from wt.docker.logs import LogLine, Stream, clean_text
from wt.logs.levels import Level
from wt.logs.record import LevelGroup, LogRecord, RecordReader, log_record

TIME = datetime(2026, 12, 23, 14, 7, 34, 500000, tzinfo=UTC)


def record(text: str, time: datetime | None = TIME) -> LogRecord:
    return log_record(LogLine(time, "stdout", text))


@pytest.mark.parametrize(
    ("text", "level", "message"),
    [
        # NestJS (Immich): the time is in the local time zone, not at the start.
        (
            "[Nest] 21  - 12/23/2026, 2:07:34 PM     LOG [Api:RouterExplorer] Mapped {/api}",
            Level.INFO,
            "[Nest] 21  - [Api:RouterExplorer] Mapped {/api}",
        ),
        # Postgres, in a time zone with a half hour.
        (
            '2026-12-23 19:37:34.123 IST [58] ERROR:  relation "x" does not exist',
            Level.ERROR,
            '[58] relation "x" does not exist',
        ),
        # nginx: the error log and the access log.
        (
            "2026/12/23 14:07:34 [error] 29#29: *1 open() failed",
            Level.ERROR,
            "29#29: *1 open() failed",
        ),
        (
            '10.0.0.1 - - [23/Dec/2026:14:07:34 +0000] "GET / HTTP/1.1" 200 5',
            None,
            '10.0.0.1 - - "GET / HTTP/1.1" 200 5',
        ),
        # Redis, Serilog, zerolog, Minecraft, Python logging, uvicorn, Rust tracing.
        (
            "1:M 23 Dec 2026 14:07:34.123 * Ready to accept connections",
            None,
            "1:M * Ready to accept connections",
        ),
        ("[14:07:34 ERR] Cannot start", Level.ERROR, "Cannot start"),
        ("[2026-12-23 14:07:34.046 +00:00 WRN] Slow", Level.WARN, "Slow"),
        ("2:07PM INF Server started port=80", Level.INFO, "Server started port=80"),
        (
            "[14:07:34] [Server thread/WARN]: Can't keep up!",
            Level.WARN,
            "[Server thread/WARN]: Can't keep up!",
        ),
        (
            "2026-12-23 14:07:34,059 - app.db - ERROR - db down",
            Level.ERROR,
            "app.db - ERROR - db down",
        ),
        (
            "INFO:     127.0.0.1:5000 - GET /health",
            Level.INFO,
            "127.0.0.1:5000 - GET /health",
        ),
        (
            "2026-12-23T14:07:34.123456Z  WARN app::db: slow query",
            Level.WARN,
            "app::db: slow query",
        ),
        # The Docker time is a little later than the time of the app.
        ("2026-12-23 14:07:32 INFO | late", Level.INFO, "late"),
        # Another moment: the time is a part of the message.
        (
            "INFO Next backup: 2026-12-24 03:00:00",
            Level.INFO,
            "Next backup: 2026-12-24 03:00:00",
        ),
        ("Last login 14:07:12 from pi", None, "Last login 14:07:12 from pi"),
        # The level word is a part of the message.
        (
            "error while reading the file",
            Level.ERROR,
            "error while reading the file",
        ),
        ("ERROR/MainProcess pool", Level.ERROR, "ERROR/MainProcess pool"),
        # Nothing else in the line: the full line shows.
        ("ERROR", Level.ERROR, "ERROR"),
        ("ERROR:", Level.ERROR, "ERROR:"),
        ("14:07:34", None, "14:07:34"),
        ("tick 1", None, "tick 1"),
        ("", None, ""),
    ],
)
def test_a_text_line(text: str, level: Level | None, message: str) -> None:
    result = record(text)

    assert (result.level, result.message) == (level, message)
    assert (result.text, result.fields, result.continues) == (text, {}, False)
    assert (result.time, result.stream) == (TIME, "stdout")


def test_a_line_with_no_docker_time_keeps_its_time() -> None:
    result = record("2026-12-23 14:07:34 ERROR db down", time=None)

    assert result.message == "2026-12-23 14:07:34 ERROR db down"


def test_a_json_line_gives_its_message_and_the_other_fields() -> None:
    line = {
        "level": 50,
        "msg": "query \x1b[31mfailed\x1b[0m",
        "err": {"message": "db down", "stack": "a\nb"},
        "ms": 12,
        "ok": None,
    }

    result = record(json.dumps(line))

    assert result.level is Level.ERROR
    assert result.message == "query failed: db down"
    assert result.fields == {
        "level": "50",
        "err": '{\n  "message": "db down",\n  "stack": "a\\nb"\n}',
        "ms": "12",
        "ok": "null",
    }


def test_a_logfmt_line_gives_its_message_and_the_other_fields() -> None:
    result = record('time=2026-12-23T14:07:34Z level=warn msg="disk \\"a\\"" free=5%')

    assert (result.level, result.message) == (Level.WARN, 'disk "a"')
    assert result.fields == {
        "time": "2026-12-23T14:07:34Z",
        "level": "warn",
        "free": "5%",
    }


@pytest.mark.parametrize(
    ("text", "summary"),
    [
        (
            '{"level":"info","time":1,"msg":"job done","job":"thumbnail","ms":53}',
            "job=thumbnail ms=53",
        ),
        ('level=warn ts=1 msg="disk full" free=5%', "free=5%"),
        (
            '{"msg":"x","ok":true,"path":"/a b","ratio":0.5}',
            'ok=true path="/a b" ratio=0.5',
        ),
        # Only in the details: no value, nested, long, or more than one line.
        ('{"msg":"x","a":null,"b":"","c":{"d":1},"e":[1],"f":"g\\nh","i":1}', "i=1"),
        (json.dumps({"msg": "x", "a": "b" * 40, "c": "d" * 41}), "a=" + "b" * 40),
        # The message has the error.
        ('{"msg":"x","err":"db down","id":7}', "id=7"),
        # Max 5 fields.
        ('{"msg":"x","a":1,"b":2,"c":3,"d":4,"e":5,"f":6}', "a=1 b=2 c=3 d=4 e=5"),
        # The message is the full line, so it has the fields.
        ('{"status":200}', ""),
        ("INFO: a=1", ""),
    ],
)
def test_the_summary_has_the_short_fields(text: str, summary: str) -> None:
    assert record(text).summary == summary


def test_a_json_line_with_no_message_shows_the_full_line() -> None:
    result = record('{"status": 200, "message": ""}')

    assert result.message == '{"status": 200, "message": ""}'
    assert result.fields == {"status": "200", "message": ""}


def test_a_json_line_with_a_broken_character_can_be_sent() -> None:
    result = record('{"msg": "a\\ud800", "b\\ud800": "c\\ud800"}')

    assert result.message == "a?"
    assert result.fields == {"b?": "c?"}


def test_a_json_line_that_is_too_deep_to_write_has_no_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def too_deep(*_: object, **__: object) -> str:
        raise RecursionError

    monkeypatch.setattr("wt.logs.record.json.dumps", too_deep)

    result = record('{"msg": "x", "data": [[]]}')

    assert (result.message, result.fields) == ("x", {})


@pytest.mark.parametrize(
    ("text", "group"),
    [
        ("FATAL: x", LevelGroup.ERROR),
        ("ERROR: x", LevelGroup.ERROR),
        ("WARN: x", LevelGroup.WARNING),
        ("INFO: x", LevelGroup.INFO),
        ("DEBUG: x", LevelGroup.DEBUG),
        ("TRACE: x", LevelGroup.DEBUG),
        ("x", LevelGroup.OTHER),
    ],
)
def test_the_legend_group_of_a_level(text: str, group: LevelGroup) -> None:
    assert record(text).group is group


def read(*texts: str, stream: Stream = "stderr") -> list[LogRecord]:
    reader = RecordReader()
    return [reader.read(LogLine(TIME, stream, text)) for text in texts]


PYTHON = [
    "ERROR:    Exception in ASGI application",
    "Traceback (most recent call last):",
    '  File "/app/db.py", line 5, in get',
    "    return data[key]",
    "           ~~~~^^^^^",
    "KeyError: 'photo'",
    "",
    "During handling of the above exception, another exception occurred:",
    "",
    "Traceback (most recent call last):",
    '  File "/app/main.py", line 9, in run',
    "app.errors.NotFound: no photo",
]
JAVA = [
    "2026-12-23 14:07:34 ERROR Job failed",
    "java.lang.IllegalStateException: boom",
    "\tat com.app.Job.run(Job.java:12)",
    "Caused by: java.io.IOException: disk full",
    "\t... 12 more",
]
NODE = [
    "[Nest] 7  - 12/23/2026, 2:07:34 PM   ERROR [JobService] Unable to run job",
    "TypeError: x is not a function",
    "    at JobService.run (/app/job.js:41:7)",
    "    at process.processTicksAndRejections (node:internal:95:5)",
]
GO = ["ERROR: panic in handler", "goroutine 1 [running]:", "\t/app/main.go:10 +0x1d"]


@pytest.mark.parametrize("trace", [PYTHON, JAVA, NODE, GO])
def test_a_stack_trace_is_a_part_of_its_error(trace: list[str]) -> None:
    records = read(*trace, "INFO: next", "  indented")

    parts = records[1 : len(trace)]
    assert records[0].continues is False
    assert all(part.continues for part in parts)
    assert {(part.level, part.group) for part in parts} == {
        (Level.ERROR, LevelGroup.ERROR)
    }
    assert [part.message for part in parts] == trace[1:]
    # An indented line after an info line stays a record, so that WT does not hide it.
    assert [item.continues for item in records[len(trace) :]] == [False, False]


def test_a_traceback_with_no_error_line_above_is_the_record() -> None:
    records = read("tick 1", *PYTHON[1:6], "tick 2")

    assert [item.continues for item in records] == [
        False,
        False,
        True,
        True,
        True,
        True,
        False,
    ]
    assert records[1].level is Level.ERROR
    assert records[-1].level is None


def test_a_warning_has_parts_too() -> None:
    [_, part] = read("WARN: old option", "  use --new")

    assert (part.continues, part.group) == (True, LevelGroup.WARNING)


@pytest.mark.parametrize(
    "text",
    [
        "ERROR: another error",
        '{"msg": "json"}',
        "  2026-12-23 14:07:34 indented, with a time",
        "plain text",
    ],
)
def test_a_new_record_after_an_error(text: str) -> None:
    [_, second] = read("ERROR: db down", text)

    assert second.continues is False


def test_a_line_of_the_other_stream_is_a_new_record() -> None:
    reader = RecordReader()
    reader.read(LogLine(TIME, "stderr", "ERROR: db down"))

    assert reader.read(LogLine(TIME, "stdout", "  indented")).continues is False


def test_a_line_of_the_other_stream_does_not_end_a_stack_trace() -> None:
    # Docker reads stdout and stderr separately, so their lines can mix.
    reader = RecordReader()
    lines: list[tuple[Stream, str]] = [
        ("stderr", "ERROR: job failed"),
        ("stdout", "WARN: slow"),
        ("stderr", "    at run (job.js:1:2)"),
        ("stdout", "  2300 ms"),
    ]

    records = [reader.read(LogLine(TIME, stream, text)) for stream, text in lines]

    assert [(item.level, item.continues) for item in records] == [
        (Level.ERROR, False),
        (Level.WARN, False),
        (Level.ERROR, True),
        (Level.WARN, True),
    ]


def test_a_later_line_is_a_new_record() -> None:
    reader = RecordReader()
    reader.read(LogLine(TIME, "stderr", "ERROR: db down"))
    near = reader.read(LogLine(TIME + timedelta(seconds=1), "stderr", "  at a"))
    late = reader.read(LogLine(TIME + timedelta(seconds=3), "stderr", "  at b"))

    assert (near.continues, late.continues) == (True, False)


def test_lines_with_no_time_can_be_parts() -> None:
    reader = RecordReader()
    reader.read(LogLine(None, "stderr", "ERROR: db down"))

    assert reader.read(LogLine(None, "stderr", "  at a")).continues is True


# Any text, and text that looks like a log line.
LINES = st.one_of(
    st.text(max_size=80),
    st.lists(
        st.sampled_from(
            [
                "2026-12-23 14:07:34",
                "[14:07:34",
                "2:07PM",
                "ERROR",
                "[warn]",
                "LOG",
                "]",
                ":",
                "-",
                "[58]",
                "msg=x",
                '{"msg":"x"}',
                "Traceback (most recent call last):",
                " ",
                "text",
            ]
        ),
        max_size=6,
    ).map(" ".join),
)


@given(st.lists(LINES, max_size=6))
def test_any_line_gives_a_record_with_its_full_text(texts: list[str]) -> None:
    reader = RecordReader()
    for raw in texts:
        text = clean_text(raw)
        result = reader.read(LogLine(TIME, "stdout", text))

        assert result.text == text
        # A line with text always shows a message.
        assert bool(result.message.strip()) or not text.strip()

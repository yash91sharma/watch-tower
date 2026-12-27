"""Tests for the Docker log decoder in wt.docker.logs, and FakeDocker logs."""

import struct
import unicodedata
from datetime import UTC, datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.factories import make_info
from tests.fake_docker import FakeDocker
from wt.docker.logs import (
    MAX_LINE_BYTES,
    LogDecoder,
    LogLine,
    clean_text,
    parse_log_line,
)

T1 = "2026-01-01T00:00:01.123456789Z"
TIME1 = datetime(2026, 1, 1, 0, 0, 1, 123456, tzinfo=UTC)


def frame(stream: int, payload: bytes) -> bytes:
    return struct.pack(">BxxxL", stream, len(payload)) + payload


def test_parse_log_line_with_a_timestamp() -> None:
    assert parse_log_line(f"{T1} hello world", "stdout") == LogLine(
        TIME1, "stdout", "hello world"
    )


def test_parse_log_line_with_whole_seconds() -> None:
    assert parse_log_line("2026-01-01T00:00:01Z hi", "stdout") == LogLine(
        datetime(2026, 1, 1, 0, 0, 1, tzinfo=UTC), "stdout", "hi"
    )


@pytest.mark.parametrize(
    ("raw", "text", "has_time"),
    [
        (f"{T1} ", "", True),
        (f"{T1}", "", True),
        ("no time here", "no time here", False),
        ("2026-99-99T00:00:00Z bad", "2026-99-99T00:00:00Z bad", False),
    ],
)
def test_parse_log_line_edge_cases(raw: str, text: str, has_time: bool) -> None:
    line = parse_log_line(raw, "stderr")

    assert line.text == text
    assert (line.time is not None) is has_time
    assert line.stream == "stderr"


def test_multiplexed_frames_give_lines_per_stream() -> None:
    decoder = LogDecoder(tty=False)
    data = frame(1, f"{T1} out\n".encode()) + frame(2, f"{T1} err\n".encode())

    lines = decoder.feed(data)

    assert lines == [LogLine(TIME1, "stdout", "out"), LogLine(TIME1, "stderr", "err")]


def test_frames_split_over_chunks() -> None:
    decoder = LogDecoder(tty=False)
    data = frame(1, f"{T1} first\n{T1} second\n".encode())

    lines = [
        *decoder.feed(data[:5]),
        *decoder.feed(data[5:20]),
        *decoder.feed(data[20:]),
    ]

    assert [line.text for line in lines] == ["first", "second"]


def test_a_line_over_two_frames_and_flush() -> None:
    decoder = LogDecoder(tty=False)

    first = decoder.feed(frame(1, f"{T1} par".encode()))
    second = decoder.feed(frame(1, b"tial\n") + frame(1, f"{T1} no newline".encode()))
    rest = decoder.flush()

    assert first == []
    assert [line.text for line in second] == ["partial"]
    assert [line.text for line in rest] == ["no newline"]
    assert decoder.flush() == []


def test_tty_stream_is_raw_and_all_stdout() -> None:
    decoder = LogDecoder(tty=True)

    lines = decoder.feed(f"{T1} tick 1\r\n{T1} tick".encode()) + decoder.feed(b" 2\r\n")

    assert lines == [
        LogLine(TIME1, "stdout", "tick 1"),
        LogLine(TIME1, "stdout", "tick 2"),
    ]


def test_bad_utf8_is_replaced() -> None:
    decoder = LogDecoder(tty=True)

    [line] = decoder.feed(b"\xff\xfe text\n")

    assert line.text.endswith("text")


@pytest.mark.anyio
async def test_fake_docker_logs_tail_and_since() -> None:
    fake = FakeDocker()
    fake.add(make_info("web"))
    lines = [
        LogLine(
            datetime(2026, 1, 1, 0, 0, second, tzinfo=UTC), "stdout", f"line {second}"
        )
        for second in range(5)
    ]
    fake.log_lines["web"] = lines

    tail = [line async for line in fake.logs("web", tail=2, since=None, follow=False)]
    since = [
        line
        async for line in fake.logs(
            "web",
            tail=None,
            since=datetime(2026, 1, 1, 0, 0, 3, tzinfo=UTC),
            follow=False,
        )
    ]

    assert tail == lines[3:]
    assert since == lines[3:]


# Log text with any characters (also newlines, "\r" and multi-byte UTF-8).
PAYLOADS = st.text(max_size=30).map(str.encode)


@given(
    frames=st.lists(st.tuples(st.sampled_from([1, 2]), PAYLOADS), max_size=8),
    cuts=st.lists(st.integers(min_value=0, max_value=500), max_size=6),
    tty=st.booleans(),
)
def test_any_chunk_split_gives_the_same_lines(
    frames: list[tuple[int, bytes]], cuts: list[int], tty: bool
) -> None:
    if tty:
        data = b"".join(payload for _, payload in frames)
    else:
        data = b"".join(frame(stream, payload) for stream, payload in frames)
    whole = LogDecoder(tty=tty)
    expected = whole.feed(data) + whole.flush()

    split = LogDecoder(tty=tty)
    lines: list[LogLine] = []
    start = 0
    for end in [*sorted({min(cut, len(data)) for cut in cuts}), len(data)]:
        lines += split.feed(data[start:end])
        start = end
    lines += split.flush()

    assert lines == expected


def test_a_long_text_with_no_newline_is_sent_in_parts() -> None:
    # For example a progress bar with "\r" and no "\n": the decoder must not keep it all.
    decoder = LogDecoder(tty=True)
    part = b"x" * MAX_LINE_BYTES

    assert decoder.feed(part[:-1]) == []
    assert decoder.feed(b"xy") == [LogLine(None, "stdout", "x" * MAX_LINE_BYTES)]
    assert decoder.feed(b"z\n") == [LogLine(None, "stdout", "yz")]
    assert decoder.flush() == []


@pytest.mark.parametrize(
    ("raw", "text"),
    [
        # Colors (NestJS in Immich), also with 256 colors, RGB and ":" in the code.
        (
            "\x1b[32m[Nest] 21  - \x1b[39m2:07:34 PM \x1b[32m    LOG\x1b[39m",
            "[Nest] 21  - 2:07:34 PM     LOG",
        ),
        ("\x1b[1;38;5;196mred\x1b[0m \x1b[38:2::1:2:3mrgb\x1b[m", "red rgb"),
        # Cursor codes.
        ("\x1b[2K\x1b[1Gdone\x1b[?25h", "done"),
        # A window title and a link. They end with BEL or with ESC \.
        ("\x1b]0;title\x07text", "text"),
        ("\x1b]8;;https://example.com\x1b\\link\x1b]8;;\x1b\\ end", "link end"),
        # Codes with 2 and 3 characters.
        ("\x1b7\x1b(Btext\x1b8", "text"),
        # A code with no end: only the start of the code goes.
        ("\x1b]0;title", "0;title"),
        ("end \x1b", "end "),
        # Control characters. The tab and the line break stay. A progress bar shows all its steps.
        ("a\x00b\x08c\x9bd", "abcd"),
        ("\tat x\nb", "\tat x\nb"),
        ("10%\r20%\r30%", "10% 20% 30%"),
        # Normal text does not change.
        ("[32m] é 日本 🙂", "[32m] é 日本 🙂"),
    ],
)
def test_clean_text_removes_the_terminal_codes(raw: str, text: str) -> None:
    assert clean_text(raw) == text


def test_a_log_line_has_clean_text() -> None:
    decoder = LogDecoder(tty=False)
    data = frame(1, f"{T1} \x1b[31mERROR\x1b[0m db\n".encode())

    # Also when a chunk ends in the middle of a code.
    lines = decoder.feed(data[:42]) + decoder.feed(data[42:])

    assert lines == [LogLine(TIME1, "stdout", "ERROR db")]


@given(st.text(max_size=60))
def test_clean_text_has_no_control_characters(raw: str) -> None:
    text = clean_text(raw)

    assert not any(
        unicodedata.category(char) == "Cc" for char in text if char not in "\t\n"
    )
    assert clean_text(text) == text

"""Unit tests for container log filtering and capping."""

from datetime import UTC, datetime

from wt.docker.logs import LogLine
from wt.mcp.log_lines import (
    MAX_LINE_CHARS,
    MAX_LOG_LINES,
    prepare_logs,
)


def _line(text: str, *, stream: str = "stdout", minute: int = 0) -> LogLine:
    return LogLine(
        time=datetime(2026, 1, 1, 0, minute % 60, tzinfo=UTC),
        stream="stderr" if stream == "stderr" else "stdout",
        text=text,
    )


def test_prepare_logs_filters_by_stream_and_text() -> None:
    lines = [
        _line("api_key=abc ERROR happened", stream="stderr"),
        _line("error on stdout", stream="stdout"),
        _line("normal line", stream="stderr"),
    ]

    matched = prepare_logs(lines, stream="stderr", text_filter="Error")

    # WT sends the text as it is in the log.
    assert [line["text"] for line in matched.lines] == ["api_key=abc ERROR happened"]
    assert matched.returned_lines == 1
    assert matched.truncated is False


def test_prepare_logs_enforces_line_char_and_byte_caps() -> None:
    many = [_line(f"line-{index:03d}") for index in range(MAX_LOG_LINES + 25)]
    capped = prepare_logs(many, max_lines=MAX_LOG_LINES)
    assert capped.returned_lines == MAX_LOG_LINES
    assert capped.truncated is True
    assert capped.lines[-1]["text"] == f"line-{MAX_LOG_LINES + 24:03d}"

    long_line = [_line("x" * (MAX_LINE_CHARS + 100))]
    clipped = prepare_logs(long_line, max_lines=10)
    assert clipped.truncated is True
    assert len(clipped.lines[0]["text"]) <= MAX_LINE_CHARS + 3

    byte_capped = prepare_logs(
        [_line(f"row-{i}-" + "a" * 80) for i in range(20)],
        max_lines=20,
        max_bytes=300,
    )
    assert byte_capped.truncated is True
    assert byte_capped.returned_lines < 20
    assert byte_capped.returned_lines >= 1

    # Single line larger than max_bytes still clips safely without dropping to empty.
    tiny_budget = prepare_logs([_line("z" * 200)], max_lines=5, max_bytes=40)
    assert tiny_budget.truncated is True
    assert tiny_budget.returned_lines == 1

    # Timestamp None is preserved cleanly.
    no_ts = prepare_logs([LogLine(time=None, stream="stdout", text="plain")])
    assert no_ts.lines == [{"time": None, "stream": "stdout", "text": "plain"}]
    assert no_ts.truncated is False

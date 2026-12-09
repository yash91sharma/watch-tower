"""Unit tests for container log secret redaction, filtering, and capping."""

from datetime import UTC, datetime

from wt.docker.logs import LogLine
from wt.mcp.redact import (
    MAX_LINE_CHARS,
    MAX_LOG_LINES,
    prepare_logs,
    redact_text,
)


def _line(text: str, *, stream: str = "stdout", minute: int = 0) -> LogLine:
    return LogLine(
        time=datetime(2026, 1, 1, 0, minute % 60, tzinfo=UTC),
        stream="stderr" if stream == "stderr" else "stdout",
        text=text,
    )


def test_redact_text_scrubs_common_secret_patterns() -> None:
    samples = [
        ("Authorization: Bearer secret_abc_123", "secret_abc_123"),
        ("Authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
        ("Connecting to https://admin:s3cr3t@db.local/app", "s3cr3t"),
        ("token=wtm_abcdef1234567890", "wtm_abcdef1234567890"),
        ("ghp_1234567890abcdefghijklmnop", "ghp_1234567890abcdefghijklmnop"),
        ("sk-proj-abcdefghijklmnopqrstuvwxyz", "sk-proj-abcdefghijklmnopqrstuvwxyz"),
        ("AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE"),
        ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signature123", "signature123"),
        ('{"api_key": "topsecretvalue", "ok": true}', "topsecretvalue"),
        ("DB_PASSWORD=hunter2 host=localhost", "hunter2"),
        ("-----BEGIN RSA PRIVATE KEY-----", "RSA PRIVATE KEY"),
    ]
    for raw, leaked in samples:
        cleaned, count = redact_text(raw)
        assert leaked not in cleaned, raw
        assert "[REDACTED]" in cleaned, raw
        assert count >= 1, raw

    plain, count = redact_text("GET /health 200 OK")
    assert plain == "GET /health 200 OK"
    assert count == 0


def test_prepare_logs_redacts_before_filtering_to_prevent_secret_oracle() -> None:
    lines = [
        _line("api_key=supersecret999 error happened", stream="stderr"),
        _line("normal startup line", stream="stdout"),
    ]
    # Filtering by the secret value must not match after redaction.
    probe = prepare_logs(lines, text_filter="supersecret999")
    assert probe.returned_lines == 0

    # Filtering by non-secret error text matches and returns redacted output.
    matched = prepare_logs(lines, stream="stderr", text_filter="ERROR")
    assert matched.returned_lines == 1
    assert matched.redacted_count >= 1
    assert "supersecret999" not in matched.lines[0]["text"]
    assert "[REDACTED]" in matched.lines[0]["text"]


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

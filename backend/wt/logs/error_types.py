"""Error types (pure): error lines and failed requests that give the same text after the
masking are one type.

The masking is the first step of Drain (the method that Loki uses to group log lines):
WT replaces the values that change from line to line. WT stops after this step, so the
same line always gives the same type.
"""

import hashlib
import re

from wt.mcp.redact import redact_text

MAX_TEXT_CHARS = 300
# WT keeps max this many error types for each container.
MAX_TYPES = 100

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
# In order: a value can contain a later one (an e-mail address has a "."; an IP address
# has numbers).
_MASKS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Text in quotes. Not the ' in a word, as in "can't".
    (re.compile(r'"[^"\n]*"|(?<!\w)\'[^\'\n]*\''), "<str>"),
    (re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"), "<email>"),
    (
        re.compile(
            r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}"
            r"-[0-9a-fA-F]{12}\b"
        ),
        "<id>",
    ),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "<ip>"),
    # Hex ids (Docker, hashes), and long tokens with letters and digits.
    (re.compile(r"\b[0-9a-fA-F]{12,}\b"), "<id>"),
    (re.compile(r"\b(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[\w-]{16,}\b"), "<id>"),
    # A number alone, not a part of a name (http2, user42).
    (re.compile(r"\b\d+(?:\.\d+)?\b"), "<num>"),
)
_SPACES = re.compile(r"\s+")


def _mask(text: str) -> str:
    text, _ = redact_text(_ANSI.sub("", text))
    for pattern, replacement in _MASKS:
        text = pattern.sub(replacement, text)
    return _SPACES.sub(" ", text).strip()


def error_text(line: str) -> str:
    """The text of the error type of an error line."""
    return _mask(line)[:MAX_TEXT_CHARS]


def request_text(method: str, path: str, status: int) -> str:
    """The text of the error type of a failed request. The part after `?` can contain
    tokens, so WT removes it.
    """
    return f"{method} {_mask(path.split('?', 1)[0])} → {status}"[:MAX_TEXT_CHARS]


def type_key(text: str) -> str:
    """The id of an error type: SHA-256 of its text (hex)."""
    return hashlib.sha256(text.encode()).hexdigest()

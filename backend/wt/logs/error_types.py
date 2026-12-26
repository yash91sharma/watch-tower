"""Error types (pure): error lines and failed requests that say the same thing are one type.

The values that change from line to line (times, numbers, ids, IP addresses) would make
each line a new type. So WT reads the line one time, word by word, and replaces each word
that has a digit. Drain (the method that Loki uses to group log lines) uses the same rule.

WT does not look for secrets: an app must not write them to its log.
"""

import hashlib
import json
import re
from collections.abc import Iterable
from typing import cast

# WT looks at this many characters of a line. A longer line must not make WT slow.
MAX_LINE_CHARS = 2000
MAX_TEXT_CHARS = 300
# WT keeps max this many error types for each container.
MAX_TYPES = 100

_VALUE = "<*>"
_EMAIL = "<email>"
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
# A word ends at a space, a quote, a bracket or one of = : , ; / ? & |
_WORD = re.compile(r"""[^\s"'`=:,;()\[\]{}<>/?&|]+""")
# Values with only signs between them, for example the parts of a time: one value.
_VALUES = re.compile(r"<\*>(?:[ :,./-]*<\*>)+")
# The time at the start of a line, also in brackets.
_START = re.compile(r"^(?:<\*>|\[<\*>\]) ")

# The fields of a JSON line with the message, and with the error. The first one with a
# text wins.
_MESSAGE_FIELDS = ("msg", "message")
_ERROR_FIELDS = ("err", "error")
# A logfmt line starts with a field, for example: time=... level=error msg="db down".
_LOGFMT_START = re.compile(r"\w+=")
_LOGFMT_FIELD = re.compile(
    r'(?:^|\s)(msg|message|err|error)=(?:"((?:[^"\\]|\\.)*)"|([^\s"]+))'
)


def _word(match: re.Match[str]) -> str:
    word = match.group()
    if "@" in word[1:-1]:
        return _EMAIL
    return _VALUE if any(char.isdigit() for char in word) else word


def _replace_values(text: str) -> str:
    # A JSON text can have a broken Unicode character that the database cannot save.
    text = text.encode(errors="replace").decode()
    return " ".join(_WORD.sub(_word, _ANSI.sub("", text)).split())


def _field(fields: dict[str, object], names: Iterable[str]) -> str:
    """The first text in these fields, or "". An error can be an object with a message."""
    for name in names:
        value = fields.get(name)
        if isinstance(value, dict):
            value = cast("dict[str, object]", value).get("message")
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _message(line: str) -> str:
    """The message and the error of a JSON or logfmt line. Else the full line."""
    fields: dict[str, object] = {}
    if line.lstrip().startswith("{"):
        try:
            # A JSON text that starts with "{" is an object.
            fields = cast("dict[str, object]", json.loads(line))
        except ValueError, RecursionError:
            return line
    elif _LOGFMT_START.match(line):
        for name, quoted, plain in _LOGFMT_FIELD.findall(line[:MAX_LINE_CHARS]):
            fields[name] = quoted.replace('\\"', '"') or plain
        if not _field(fields, _MESSAGE_FIELDS):
            return line
    parts = (_field(fields, _MESSAGE_FIELDS), _field(fields, _ERROR_FIELDS))
    # dict.fromkeys: the same text two times shows once.
    return ": ".join(dict.fromkeys(part for part in parts if part)) or line


def error_text(line: str) -> str:
    """The text of the error type of an error line."""
    text = _VALUES.sub(_VALUE, _replace_values(_message(line)[:MAX_LINE_CHARS]))
    return _START.sub("", text)[:MAX_TEXT_CHARS]


def request_text(method: str, path: str, status: int) -> str:
    """The text of the error type of a failed request. The part after `?` changes with
    each request, so WT removes it.
    """
    path = _replace_values(path.split("?", 1)[0][:MAX_LINE_CHARS])
    return f"{method} {path} → {status}"[:MAX_TEXT_CHARS]


def type_key(text: str) -> str:
    """The id of an error type: SHA-256 of its text (hex)."""
    return hashlib.sha256(text.encode()).hexdigest()

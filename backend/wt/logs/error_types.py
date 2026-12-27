"""Error types (pure): error lines and failed requests that say the same thing are one type.

The values that change from line to line (times, numbers, ids, IP addresses) would make
each line a new type. So WT reads the line one time, word by word, and replaces each word
that has a digit. Drain (the method that Loki uses to group log lines) uses the same rule.

WT does not look for secrets: an app must not write them to its log.
"""

import hashlib
import re
from datetime import timedelta

from wt.docker.logs import clean_text
from wt.logs.fields import fields_message, line_fields

# WT looks at this many characters of a line. A longer line must not make WT slow.
MAX_LINE_CHARS = 2000
MAX_TEXT_CHARS = 300
# WT keeps max this many error types for each container.
MAX_TYPES = 100
# An error type is "new" when WT first saw it in the last 24 hours, and WT has more than
# 24 hours of data of the container.
NEW_TYPE_AGE = timedelta(hours=24)

_VALUE = "<*>"
_EMAIL = "<email>"
# A word ends at a space, a quote, a bracket or one of = : , ; / ? & |
_WORD = re.compile(r"""[^\s"'`=:,;()\[\]{}<>/?&|]+""")
# Values with only signs between them, for example the parts of a time: one value.
_VALUES = re.compile(r"<\*>(?:[ :,./-]*<\*>)+")
# The time at the start of a line, also in brackets.
_START = re.compile(r"^(?:<\*>|\[<\*>\]) ")


def _word(match: re.Match[str]) -> str:
    word = match.group()
    if "@" in word[1:-1]:
        return _EMAIL
    return _VALUE if any(char.isdigit() for char in word) else word


def _replace_values(text: str) -> str:
    # A JSON text can have a broken Unicode character that the database cannot save.
    text = text.encode(errors="replace").decode()
    return " ".join(_WORD.sub(_word, clean_text(text)).split())


def _message(line: str) -> str:
    """The message and the error of a JSON or logfmt line. Else the full line."""
    fields = line_fields(line)
    return (fields_message(fields) if fields else "") or line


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

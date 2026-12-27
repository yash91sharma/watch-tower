"""The fields of a JSON or logfmt log line (pure)."""

import json
import re
from collections.abc import Iterable
from typing import cast

# The fields with the message, and with the error. The first one with a text wins.
MESSAGE_FIELDS = ("msg", "message")
_ERROR_FIELDS = ("err", "error")
# WT looks at this many characters of a logfmt line. A longer line must not make WT slow.
_MAX_LOGFMT_CHARS = 2000
# A logfmt line starts with a field, for example: time=... level=error msg="db down".
_LOGFMT_START = re.compile(r"\w+=")
_LOGFMT_FIELD = re.compile(r'(?:^|\s)([\w.@/-]+)=(?:"((?:[^"\\]|\\.)*)"|([^\s"]*))')


def line_fields(line: str) -> dict[str, object] | None:
    """The fields of a JSON line, or of a logfmt line with a message. Else None."""
    if line.lstrip().startswith("{"):
        try:
            # A JSON text that starts with "{" is an object.
            return cast("dict[str, object]", json.loads(line))
        except ValueError, RecursionError:
            # Not JSON, too deep for the parser, or a bad number.
            return None
    if not _LOGFMT_START.match(line):
        return None
    fields: dict[str, object] = {
        name: quoted.replace('\\"', '"') or plain
        for name, quoted, plain in _LOGFMT_FIELD.findall(line[:_MAX_LOGFMT_CHARS])
    }
    return fields if first_text(fields, MESSAGE_FIELDS) else None


def first_text(fields: dict[str, object], names: Iterable[str]) -> str:
    """The first text in these fields, or "". An error can be an object with a message."""
    for name in names:
        value = fields.get(name)
        if isinstance(value, dict):
            value = cast("dict[str, object]", value).get("message")
        if isinstance(value, str) and value.strip():
            return value
    return ""


def fields_message(fields: dict[str, object]) -> str:
    """The message and the error, or "" if the line has none."""
    parts = (first_text(fields, MESSAGE_FIELDS), first_text(fields, _ERROR_FIELDS))
    # dict.fromkeys: the same text two times shows once.
    return ": ".join(dict.fromkeys(part for part in parts if part))

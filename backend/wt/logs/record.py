"""Log records (pure): a log line of any app as time, level, message and fields.

WT has general rules, not rules for one app. If no rule matches, the message is the full
line. `text` always has the full line, so WT loses nothing.
"""

import json
import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum

from wt.docker.logs import LogLine, Stream, clean_text
from wt.logs.fields import (
    ERROR_FIELDS,
    MESSAGE_FIELDS,
    fields_message,
    line_fields,
)
from wt.logs.levels import LEVEL_FIELDS, Level, line_level, word_level


class LevelGroup(StrEnum):
    """The levels in the legend of the log view. The value is the label."""

    ERROR = "Error"
    WARNING = "Warning"
    INFO = "Info"
    DEBUG = "Debug"
    OTHER = "Other"


_GROUPS: dict[Level | None, LevelGroup] = {
    Level.FATAL: LevelGroup.ERROR,
    Level.ERROR: LevelGroup.ERROR,
    Level.WARN: LevelGroup.WARNING,
    Level.INFO: LevelGroup.INFO,
    Level.DEBUG: LevelGroup.DEBUG,
    Level.TRACE: LevelGroup.DEBUG,
    None: LevelGroup.OTHER,
}


@dataclass(frozen=True)
class LogRecord:
    """A log line for the browser."""

    # The Docker time. None if the line has no time.
    time: datetime | None
    stream: Stream
    level: Level | None
    group: LevelGroup
    # The line with no time and no level, or the message of a JSON or logfmt line.
    message: str
    # The other fields of a JSON or logfmt line.
    fields: dict[str, str]
    # The short fields for the row, for example "job=thumbnail ms=53".
    summary: str
    # The full line.
    text: str
    # True: a part of the record above, for example a line of a stack trace.
    continues: bool


# An app writes its time near the start of the line.
_MAX_TIME_END = 100
_DATE = (
    r"(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"  # 2026-12-23
    r"|\d{1,2}[-/.]\d{1,2}[-/.]\d{4}"  # 12/23/2026
    r"|\d{1,2}[ /-]?[A-Z][a-z]{2}[ /-]?\d{4}"  # 23/Dec/2026
    r"|(?:[A-Z][a-z]{2} )?[A-Z][a-z]{2} +\d{1,2}(?: \d{4})?)"  # Wed Dec 23 2026
)
_ZONE = r"Z|UTC|GMT|BST|IST|JST|(?:CE|EE|WE)S?T|[ACEMP][SD]T|[+-]\d{2}:?\d{2}"
_TIME = re.compile(
    rf"(?<![\w:.])(?:{_DATE}(?:, ?|[T: ] *))?"
    r"\d{1,2}:(?P<minute>\d{2})"
    r"(?::(?P<second>\d{2})(?:[.,]\d+)?(?: ?[AP]M)?| ?[AP]M)"
    rf"(?: ?(?:{_ZONE}))?(?![\w:])",
    re.ASCII,
)
# The app writes the line, then Docker adds its time: they can differ a little.
_MAX_TIME_DIFFERENCE = 2
# Time zones differ by a multiple of 15 minutes, so WT compares only the time in these.
_QUARTER = 15 * 60
# The signs between the time, the level and the message.
_SEPARATOR = re.compile(r"(?:\s|[:|,]|-(?=\s))*")
# A level word at the start, also after a process id: "ERROR ", "[error] ", "[58] LOG: ".
_LEVEL = re.compile(
    r"(?P<pid>\[\d+\]:?\s+)?"
    r"(?:\[ ?(?P<tag>[A-Za-z]+) ?\]:?|(?P<word>[A-Za-z]+)(?P<end>:|\s*\||\s+-(?=\s)|(?=\s)))"
    r"(?=\s|$)",
    re.ASCII,
)


def _same_moment(match: re.Match[str], time: datetime) -> bool:
    """The time in the line is the Docker time, in any time zone."""
    second = match["second"]
    app = int(match["minute"]) * 60 + int(second or 0)
    behind = (time.minute * 60 + time.second - app) % _QUARTER
    # "7:00AM" has no seconds: it is right for the full minute.
    longest = _MAX_TIME_DIFFERENCE + (0 if second else 59)
    return behind <= longest or behind >= _QUARTER - _MAX_TIME_DIFFERENCE


def _without_level(text: str, level: Level | None) -> str:
    match = _LEVEL.match(text)
    if level is None or match is None:
        return text
    word = match["tag"] or match["word"]
    # "error while reading": the word is a part of the message.
    is_label = match["tag"] or match["end"] or word.isupper()
    if not is_label or word_level(word) is not level:
        return text
    rest = _SEPARATOR.sub("", text[match.end() :], count=1)
    return (match["pid"] or "") + rest if rest else text


def _text_message(line: LogLine, level: Level | None) -> str:
    """The text with no time and no level, if WT is sure about them."""
    text = line.text
    match = _TIME.search(text, 0, _MAX_TIME_END)
    if match is None or line.time is None or not _same_moment(match, line.time):
        return _without_level(text, level)
    before, after = text[: match.start()], text[match.end() :]
    if before.endswith(("[", "(")):
        if after.startswith(("]", ")")):
            before, after = before[:-1], after[1:]
        else:
            # "[09:58:00 ERR] text": the level has the same brackets.
            after = before[-1] + after.lstrip()
            before = before[:-1]
    after = _without_level(_SEPARATOR.sub("", after, count=1), level)
    return f"{before.rstrip()} {after}".strip() or text


def _field_text(value: object) -> str:
    text = (
        value
        if isinstance(value, str)
        else json.dumps(value, ensure_ascii=False, indent=2)
    )
    # A JSON text can have a broken Unicode character that WT cannot send.
    return clean_text(text).encode(errors="replace").decode()


# The row has a column for these, or they are a part of the message.
_NOT_IN_SUMMARY = {
    *LEVEL_FIELDS,
    *MESSAGE_FIELDS,
    *ERROR_FIELDS,
    *("time", "ts", "timestamp", "@timestamp", "@t", "datetime", "date"),
}
_MAX_SUMMARY_FIELDS = 5
_MAX_SUMMARY_VALUE = 40


def _summary(fields: dict[str, object]) -> str:
    """The first short fields as "name=value". The details of the row have all fields."""
    parts: list[str] = []
    for name, value in fields.items():
        if name in _NOT_IN_SUMMARY or not isinstance(value, str | int | float):
            continue
        text = _field_text(value)
        if not text or len(text) > _MAX_SUMMARY_VALUE or "\n" in text:
            continue
        parts.append(
            f'{_field_text(name)}="{text}"'
            if " " in text
            else f"{_field_text(name)}={text}"
        )
    return " ".join(parts[:_MAX_SUMMARY_FIELDS])


def _structured(line: LogLine) -> tuple[str, dict[str, str], str] | None:
    """The message, the other fields and the summary of a JSON or logfmt line."""
    fields = line_fields(line.text)
    if fields is None:
        return None
    message = _field_text(fields_message(fields)).strip()
    try:
        others = {
            _field_text(name): _field_text(value)
            for name, value in fields.items()
            if not (message and name in MESSAGE_FIELDS)
        }
    except RecursionError:
        # The JSON reader can go deeper than the JSON writer.
        others = {}
    # With no message, the row shows the full line, so it has the fields.
    return message or line.text, others, _summary(fields) if message else ""


def log_record(line: LogLine) -> LogRecord:
    """The record of one line. It does not look at the lines above: see RecordReader."""
    level = line_level(line.text)
    message, fields, summary = _structured(line) or (
        _text_message(line, level),
        {},
        "",
    )
    return LogRecord(
        time=line.time,
        stream=line.stream,
        level=level,
        group=_GROUPS[level],
        message=message,
        fields=fields,
        summary=summary,
        text=line.text,
        continues=False,
    )


_TRACEBACK = "Traceback (most recent call last):"
# The lines of a stack trace that do not start with a space.
_TRACE_LINE = re.compile(
    r"Traceback \(most recent call last\):"
    r"|During handling of the above exception, another exception occurred:"
    r"|The above exception was the direct cause of the following exception:"
    r"|Caused by: "
    r"|goroutine \d+ \["
    # "java.io.IOException: text", "TypeError: text"
    r"|[\w$.]+(?:Error|Exception)(?::|$)",
    re.ASCII,
)
# An app writes a stack trace at once. A later line is not a part of it.
_MAX_GAP = timedelta(seconds=1)


class RecordReader:
    """The lines of one log, in order, to records. A line of a stack trace is a part of
    the warning or error above it in the same stream, and gets its level.
    """

    def __init__(self) -> None:
        # Docker reads stdout and stderr separately, so a line of one stream can come
        # between an error and its stack trace in the other stream.
        self._streams: dict[Stream, _StreamReader] = {
            "stdout": _StreamReader(),
            "stderr": _StreamReader(),
        }

    def read(self, line: LogLine) -> LogRecord:
        return self._streams[line.stream].read(line)


class _StreamReader:
    """The state of one stream for RecordReader."""

    def __init__(self) -> None:
        # The warning or error that can get more lines, and the last line of it.
        self._parent: LogRecord | None = None
        self._last_time: datetime | None = None
        # True after the "Traceback" line of Python, until the line with the exception.
        self._in_traceback = False

    def read(self, line: LogLine) -> LogRecord:
        record = log_record(line)
        parent = self._parent
        if parent is not None and self._is_part(record):
            record = replace(
                record,
                level=parent.level,
                group=parent.group,
                message=record.text,
                continues=True,
            )
        elif record.group in (LevelGroup.ERROR, LevelGroup.WARNING):
            self._parent = record
        else:
            self._parent = None
        self._last_time = record.time
        if record.text.startswith(_TRACEBACK):
            self._in_traceback = True
        elif record.text[:1].strip():
            self._in_traceback = False
        return record

    def _is_part(self, record: LogRecord) -> bool:
        if record.message != record.text:
            # A line with its own time, level or fields is a new record.
            return False
        if (
            record.time is not None
            and self._last_time is not None
            and record.time - self._last_time > _MAX_GAP
        ):
            return False
        text = record.text
        return (
            not text[:1].strip()
            or self._in_traceback
            or _TRACE_LINE.match(text) is not None
        )

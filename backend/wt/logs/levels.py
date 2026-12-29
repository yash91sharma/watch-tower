"""The level of a log line (pure).

1. A JSON line: the level field (`level`, `severity`, `severityText`, `@l`, `lvl`,
   `log.level`) or a number (`severityNumber`, or a pino number in `level`).
2. A logfmt line: `level=`, `lvl=` or `severity=`.
3. A text line: the Dozzle rules. `text_level` is a port of guessFromString in
   internal/container/logparse/level_guesser.go (https://github.com/amir20/dozzle).
   WT adds the Python traceback line.

The Dozzle part has this license:

MIT License. Copyright (c) 2025 Amir Raminfar.
Permission is hereby granted, free of charge, to any person obtaining a copy of this
software and associated documentation files (the "Software"), to deal in the Software
without restriction, including without limitation the rights to use, copy, modify, merge,
publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons
to whom the Software is furnished to do so, subject to the following conditions: The above
copyright notice and this permission notice shall be included in all copies or
substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY
OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL
THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY,
WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION
WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"""

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import cast


class Level(StrEnum):
    ERROR = "error"
    WARN = "warn"
    INFO = "info"
    DEBUG = "debug"
    TRACE = "trace"
    FATAL = "fatal"


def is_error(level: Level | None) -> bool:
    """Error lines are the lines with the level error or fatal."""
    return level in (Level.ERROR, Level.FATAL)


# The words for each level. The first word of each group is the level name.
_LEVEL_WORDS: tuple[tuple[Level, tuple[str, ...]], ...] = (
    (Level.ERROR, ("error", "err", "eror", "fail")),
    (Level.WARN, ("warn", "warning", "wrn")),
    (Level.INFO, ("info", "inf", "information", "notice", "note")),
    (Level.DEBUG, ("debug", "dbg", "dbug")),
    (
        Level.TRACE,
        ("trace", "trce", "verbose", "vrb", "ver", "vbs", "tracedebug", "heavydebug"),
    ),
    (Level.FATAL, ("fatal", "sev", "severe", "crit", "critical", "emerg")),
)
_WORDS: dict[str, Level] = {
    word: level for level, words in _LEVEL_WORDS for word in words
}
# Words that are a level only in capitals: "LOG" (Postgres, NestJS) and "PANIC" (Postgres).
_UPPER_ONLY: dict[str, Level] = {"LOG": Level.INFO, "PANIC": Level.FATAL}
# Words that are a level only in a field or in brackets, because they are also normal
# words: "[alert]" (nginx), "FTL" (Pi-hole), "TRC-20" (a token).
_TAGGED_ONLY: dict[str, Level] = {
    "alert": Level.FATAL,
    "emergency": Level.FATAL,
    "ftl": Level.FATAL,
    "pnc": Level.FATAL,
    "trc": Level.TRACE,
}
_LETTERS: dict[str, Level] = {
    "E": Level.ERROR,
    "W": Level.WARN,
    "I": Level.INFO,
    "D": Level.DEBUG,
    "T": Level.TRACE,
    "F": Level.FATAL,
    "V": Level.TRACE,
}

# Reverse order puts "warning" before "warn", so that the longer word matches first.
_JOINED = "|".join(sorted(_WORDS, reverse=True))
_UPPER_ONLY_JOINED = "|".join(sorted(_UPPER_ONLY))
_UPPER = _JOINED.upper() + "|" + _UPPER_ONLY_JOINED
_TAGGED_JOINED = "|".join(sorted(_TAGGED_ONLY))

# All patterns are ASCII, as in Go: \w, \d and \s do not match other scripts.
_A = re.ASCII
_AI = re.ASCII | re.IGNORECASE


@dataclass(frozen=True)
class _Matcher:
    """A pattern with 1 group: the level word, or 1 letter if `letter` is true."""

    pattern: re.Pattern[str]
    letter: bool = False

    def level(self, word: str) -> Level:
        if self.letter:
            return _LETTERS[word[0]]
        if word in _UPPER_ONLY:
            return _UPPER_ONLY[word]
        lower = word.lower()
        return _TAGGED_ONLY.get(lower) or _WORDS[lower]


def _m(pattern: str, flags: int = _A, letter: bool = False) -> _Matcher:
    return _Matcher(re.compile(pattern, flags), letter)


# The steps, highest confidence first. The first step that finds a level gives it.
# In one step, 2 different levels give no level: WT does not guess.
_STEPS: tuple[tuple[_Matcher, ...], ...] = (
    # 1. At the start of the line: "ERROR: ...", "INF ...", klog "E0806 14:55:55.980915",
    #    Serilog "[09:58:00 ERR]", Asterisk "[...] WARNING[1]:", Monolog "app.ERROR: ",
    #    Minecraft "[...] [Server thread/INFO]", zerolog "7:00AM FTL".
    (
        _m(rf"^({_JOINED})(?:[^a-z0-9]|\d+\s|$)", _AI),
        _m(rf"^({_UPPER_ONLY_JOINED})(?::?\s|$)"),
        _m(r"^([EWIDFTV])\d{4} \d{2}:\d{2}:\d{2}\.\d{6}", letter=True),
        _m(rf"^\[[^\]]*\d\s+({_JOINED}|ftl|pnc|trc)\s*\]", _AI),
        _m(rf"^\[[^\]]*\d\]\s+({_JOINED})\[\d+\](?:\[[^\]]+\])?:", _AI),
        _m(
            r"^(?:\[\d[^\]]*\]\s+)?[\w-]+\."
            r"(DEBUG|INFO|NOTICE|WARNING|ERROR|CRITICAL|ALERT|EMERGENCY):\s"
        ),
        _m(rf"^\[[^\]]*\d\] \[[^\]]+/({_UPPER})\]"),
        _m(r"^\d{1,2}:\d{2}(?:AM|PM) (FTL|PNC|TRC)(?:\s|$)"),
    ),
    # 2. Alone in brackets: "[ERROR]", "[E]". Not a bracket after a name: "items[I]".
    (
        _m(rf"\[ ?({_JOINED}) ?\]", _AI),
        _m(r"(?:^|[^\w])\[([EWIDFTV])\]", letter=True),
    ),
    # 3. Signale and consola: the first word after the marker. The class does not have the
    #    marker: else a line with many markers takes quadratic time.
    (_m(rf"\u203a[^a-z\u203a]*({_JOINED})(?:[^a-z0-9]|$)", _AI),),
    # 4. After a colon: "Zigbee2MQTT:info", "::INFO::", "[1]: INFO". A space after the
    #    colon only before capitals, so that "msg: error handling" does not match.
    (
        _m(rf":({_JOINED})(?:[^a-z0-9]|$)", _AI),
        _m(rf":\s+({_UPPER})(?:\s|$)"),
    ),
    # 5. A quoted word in capitals: LL="ERROR".
    (_m(rf'"({_UPPER})"'),),
)
# In the middle of the line: a word in capitals ("123 ERROR foo"), or a word before
# / | : or - ("app INFO| x"). The first one in the line wins: a logger writes its level
# before its message.
_MID_LINE: tuple[_Matcher, ...] = (
    _m(rf"\s({_UPPER})(?::?\s)"),
    _m(rf" ({_JOINED})[/|:-]", _AI),
)
_TAGGED_BRACKET = re.compile(rf"\[ ?({_TAGGED_JOINED}) ?\]", _AI)
_TIMESTAMP = re.compile(
    r"^(?:\d{4}[-/]\d{2}[-/]\d{2}"
    r"(?:[T ](?:\d{2}:\d{2}:\d{2}(?:[.,]\d+)?Z?|\d{2}:\d{2}(?:AM|PM)))?\s+)",
    _A,
)
_TRACEBACK = "Traceback (most recent call last):"


def text_level(text: str) -> Level | None:
    """The level of a text line, or None if it has no clear level."""
    text = _TIMESTAMP.sub("", text, count=1)
    if text.startswith(_TRACEBACK):
        return Level.ERROR
    for step in _STEPS:
        found: Level | None = None
        for matcher in step:
            for match in matcher.pattern.finditer(text):
                level = matcher.level(match.group(1))
                if found is None:
                    found = level
                elif found != level:
                    return None
        if found is not None:
            return found
    return _mid_line_level(text)


def _mid_line_level(text: str) -> Level | None:
    result: Level | None = None
    first = -1
    for matcher in _MID_LINE:
        found: Level | None = None
        at = -1
        clear = True
        for match in matcher.pattern.finditer(text):
            level = matcher.level(match.group(1))
            if at < 0:
                found, at = level, match.start(1)
            elif found != level:
                clear = False
        if at >= 0 and (first < 0 or at < first):
            result, first = (found if clear else None), at
    if first < 0:
        match = _TAGGED_BRACKET.search(text)
        if match is not None:
            return _TAGGED_ONLY[match.group(1).lower()]
    return result


# JSON fields, in order. The first field that gives a level wins.
LEVEL_FIELDS = ("level", "severity", "severityText", "@l", "lvl", "log.level")
# Pino and Bunyan: the number in `level`.
_PINO = {
    10: Level.TRACE,
    20: Level.DEBUG,
    30: Level.INFO,
    40: Level.WARN,
    50: Level.ERROR,
    60: Level.FATAL,
}
_LOGFMT = re.compile(r'(?:^|\s)(?:level|lvl|severity)="?([A-Za-z]+)', _AI)


def word_level(value: str) -> Level | None:
    """A level field value: "ERROR", "Information", "WARN2" (OpenTelemetry)."""
    word = value.strip().rstrip("1234").lower()
    return _WORDS.get(word) or _TAGGED_ONLY.get(word) or _UPPER_ONLY.get(word.upper())


def _otel_level(number: int) -> Level | None:
    """The OpenTelemetry severity number: 1-4 trace, 5-8 debug, ... 21-24 fatal."""
    if not 1 <= number <= 24:
        return None
    return (Level.TRACE, Level.DEBUG, Level.INFO, Level.WARN, Level.ERROR, Level.FATAL)[
        (number - 1) // 4
    ]


def _field_level(value: object, numbers: dict[int, Level]) -> Level | None:
    if isinstance(value, str):
        return word_level(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return numbers.get(value)
    return None


def json_level(data: dict[str, object]) -> Level | None:
    """The level of a JSON log line, from its fields."""
    log = data.get("log")
    fields: dict[str, object] = dict(data)
    if isinstance(log, dict) and "level" in log:
        fields.setdefault("log.level", cast("dict[str, object]", log)["level"])
    for key in LEVEL_FIELDS:
        if key in fields:
            level = _field_level(fields[key], _PINO if key == "level" else {})
            if level is not None:
                return level
    number = fields.get("severityNumber")
    if isinstance(number, str) and number.isdigit():
        return _otel_level(int(number))
    if isinstance(number, int) and not isinstance(number, bool):
        return _otel_level(number)
    return None


def line_level(text: str) -> Level | None:
    """The level of a log line, or None if it has no clear level."""
    stripped = text.strip()
    if stripped.startswith("{"):
        try:
            # A JSON text that starts with "{" is an object.
            return json_level(cast("dict[str, object]", json.loads(stripped)))
        except ValueError, RecursionError:
            # Not JSON, too deep for the parser, or a bad number: read it as text.
            pass
    match = _LOGFMT.search(text)
    if match is not None:
        level = word_level(match.group(1))
        if level is not None:
            return level
    return text_level(text)

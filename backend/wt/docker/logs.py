"""Docker log lines: the frame decoder, the timestamp parser and the clean text (pure).

Docker sends `GET /containers/{id}/logs` with a timestamp on each line. With no TTY the
stream has frames that tell stdout from stderr.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from wt.docker.parse import docker_time

Stream = Literal["stdout", "stderr"]


@dataclass(frozen=True)
class LogLine:
    # From the Docker timestamp. None if the line has no timestamp.
    time: datetime | None
    stream: Stream
    text: str

    @property
    def time_text(self) -> str | None:
        """The time as text, for example "2026-01-01T12:00:00.123456Z"."""
        return self.time.isoformat().replace("+00:00", "Z") if self.time else None


# The terminal codes of ECMA-48: colors and cursor (CSI), strings (OSC and others, for
# example a window title or a link: the end is BEL or ESC \), and the short codes.
_TERMINAL_CODE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b[\]PX^_][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[ -/]*[0-~]"
)
# All control characters, but not the tab and the line break (a JSON text can have it).
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean_text(text: str) -> str:
    """The text with no terminal codes and no control characters. The tab and the line
    break stay. A "\\r" (a progress bar) becomes a space, so that the words before and
    after it stay apart.
    """
    return _CONTROL.sub("", _TERMINAL_CODE.sub("", text).replace("\r", " "))


def parse_log_line(raw: str, stream: Stream) -> LogLine:
    """Split "<RFC 3339 time with ns> <text>" into time and clean text."""
    stamp, _, text = raw.partition(" ")
    time = docker_time(stamp)
    if time is None:
        return LogLine(None, stream, clean_text(raw))
    return LogLine(time, stream, clean_text(text))


# The size of a frame header in the log stream.
_HEADER = 8
# The most bytes of a text with no newline that the decoder keeps. A longer text (for
# example a progress bar with "\r") becomes lines of this size.
MAX_LINE_BYTES = 1024 * 1024


class LogDecoder:
    """Bytes from GET /containers/{id}/logs to lines.

    With no TTY, Docker sends frames: 1 byte stream (1 stdout, 2 stderr), 3 bytes zero,
    4 bytes length, then the data. aiodocker drops the stream byte, so WT reads the frames
    itself. With a TTY, Docker sends one raw stream: all lines are stdout.
    """

    def __init__(self, tty: bool) -> None:
        self._tty = tty
        self._buffer = bytearray()
        self._partial: dict[Stream, bytes] = {"stdout": b"", "stderr": b""}

    def feed(self, data: bytes) -> list[LogLine]:
        if self._tty:
            return self._lines("stdout", data)
        self._buffer.extend(data)
        buf = self._buffer
        size = len(buf)
        pos = 0
        lines: list[LogLine] = []
        while size - pos >= _HEADER:
            length = int.from_bytes(buf[pos + 4 : pos + _HEADER])
            end = pos + _HEADER + length
            if size < end:
                break
            stream: Stream = "stderr" if buf[pos] == 2 else "stdout"
            lines.extend(self._lines(stream, bytes(buf[pos + _HEADER : end])))
            pos = end
        del buf[:pos]
        return lines

    def flush(self) -> list[LogLine]:
        """The last lines with no newline."""
        lines: list[LogLine] = []
        for stream, rest in self._partial.items():
            if rest:
                lines.append(_line(rest, stream))
                self._partial[stream] = b""
        return lines

    def _lines(self, stream: Stream, data: bytes) -> list[LogLine]:
        if self._partial[stream]:
            data = self._partial[stream] + data
        *complete, rest = data.split(b"\n")
        lines = [_line(raw, stream) for raw in complete]
        while len(rest) >= MAX_LINE_BYTES:
            lines.append(_line(rest[:MAX_LINE_BYTES], stream))
            rest = rest[MAX_LINE_BYTES:]
        self._partial[stream] = rest
        return lines


def _line(raw: bytes, stream: Stream) -> LogLine:
    return parse_log_line(raw.decode(errors="replace").removesuffix("\r"), stream)

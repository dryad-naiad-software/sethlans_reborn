# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The newest lines of a Sethlans log file (#895).

:func:`read_log` reads the end of ``<name>.log`` and, when that file is short because it was just rotated, the end of
``<name>.log.1``; never more than about ``MAX_READ`` bytes in memory. The lines come back masked and within the
limits of :mod:`shared.log_lines`.

Both programs log as ``[2026-01-31 12:00:00] [INFO] [logger] message``, in the time zone of their own process, and
read only their own log. What does not begin like that belongs to the line above it.
"""
import logging
import os
import re
from contextlib import contextmanager
from datetime import datetime, timezone

from shared.log_lines import LEVELS, MAX_TEXT, newest_that_fit
from shared.log_masking import mask, readable

MAX_READ = 1024 * 1024
_START = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] \[([^\]\n]{1,32})\] (?=\[)", re.MULTILINE | re.ASCII)
_START_BYTES = re.compile(_START.pattern.encode(), re.MULTILINE)
_LONGEST_START = 64  # bytes
_HEAD_READ = 4096
_LONG = 64 * 1024  # with less read of a long line, its shown end could begin in the middle of a secret


def _handlers_of(path) -> list:
    """This process's log handlers that write ``path``."""
    loggers = [logging.root, *logging.root.manager.loggerDict.values()]
    found = {id(handler): handler for logger in loggers for handler in getattr(logger, "handlers", ())
             if isinstance(handler, logging.FileHandler)}
    wanted = os.path.normcase(os.path.abspath(path))
    return [handler for handler in found.values() if os.path.normcase(handler.baseFilename) == wanted]


@contextmanager
def _no_rotation(path):
    """Keep this process from writing or rotating ``path`` meanwhile.

    Else a line could be read twice, and on Windows a file that is open for reading cannot be renamed: the rotation
    would fail and lose the line that asked for it.
    """
    handlers = _handlers_of(path)
    for handler in handlers:
        handler.acquire()
    try:
        yield
    finally:
        for handler in handlers:
            handler.release()


def _start_of_line_at(file, end: int) -> tuple[bytes, bool]:
    """The beginning of the line that ``end`` lies in, looked for backwards, one block in memory at a time.

    And whether it reaches up to ``end``. Else it is masked here, before it is cut: what it ends with may be half a
    secret.
    """
    window = end
    while end > 0:
        begin = max(0, end - MAX_READ)
        file.seek(begin)
        block = file.read(end - begin + _LONGEST_START)
        # A block may begin within a line; the next one reaches over its beginning.
        starts = [match.start() for match in _START_BYTES.finditer(block) if match.start() > 0 or begin == 0]
        if starts:
            file.seek(begin + starts[-1])
            length = window - begin - starts[-1]
            if length <= _HEAD_READ:
                return file.read(length), True
            head = mask(readable(file.read(_HEAD_READ).decode("utf-8", "replace")))
            return head[:MAX_TEXT // 2].encode("utf-8"), False
        end = begin
    return b"", False


def _end_of(path, limit: int) -> tuple[bytes, bool]:
    """The last ``limit`` bytes of ``path`` and whether that is all of it; a missing file is empty.

    When one line (a program's whole output, say) is longer than that, its beginning comes before its end.
    """
    try:
        with open(path, "rb") as file:
            start = max(0, os.fstat(file.fileno()).st_size - limit)
            file.seek(start)
            data = file.read(limit)
            if start > 0 and limit >= _LONG and not _START_BYTES.search(data, data.find(b"\n") + 1):
                head, whole = _start_of_line_at(file, start)
                # What is left out between the two may have held the name of a secret the end begins in.
                data = b"\n" + head + (data if whole else b"\n[...]\n" + data.partition(b"\n")[2])
            return data, start == 0
    except FileNotFoundError:
        return b"", True


def _split(data: bytes, whole: bool) -> list:
    """``(local time or None, level or None, text)`` of each line in ``data``, oldest first.

    Of a file that was not read from its beginning, everything before the first complete line is dropped: it may
    begin in the middle of a secret, which could then not be recognised.
    """
    text = data.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
    if not whole:
        text = text[text.find("\n") + 1:]
    starts = list(_START.finditer(text))
    before = text[:starts[0].start() if starts else len(text)].strip("\n")
    lines = [(None, None, before)] if whole and before else []
    ends = [match.start() for match in starts[1:]] + [len(text)]
    lines += [(*match.groups(), text[match.end():end].rstrip("\n")) for match, end in zip(starts, ends)]
    return lines


def _utc(local: str | None) -> str | None:
    """A time of the log, written in this process's time zone, as UTC; ``None`` when it is no real time."""
    try:
        time = datetime.strptime(local or "", "%Y-%m-%d %H:%M:%S").astimezone(timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None
    return time.replace(tzinfo=None).isoformat() + "Z"


def read_log(path, without: str | None = None) -> tuple[list, bool]:
    """The newest lines of the log at ``path``, oldest first, and whether older ones were left out.

    The lines of the logger ``without`` and of its children are not among them.
    A log that does not exist has no lines. Raises ``OSError`` when a file is there and cannot be read.
    """
    with _no_rotation(path):
        newer, whole = _end_of(path, MAX_READ)
        older, older_whole = _end_of(f"{path}.1", MAX_READ - len(newer)) if whole else (b"", False)
    found = _split(older, older_whole) + _split(newer, whole)
    if without is not None:
        found = [line for line in found if not line[2].startswith((f"[{without}]", f"[{without}."))]
    lines, cut = newest_that_fit(
        {"at": _utc(at), "level": level if level in LEVELS else None, "text": text} for at, level, text in reversed(found))
    return lines, cut or not (whole and older_whole)

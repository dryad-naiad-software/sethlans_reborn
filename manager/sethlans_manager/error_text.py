# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""One short line for an exception whose full text may hold database details.

Used for the exit-11 reasons of a failed migrate, collectstatic or first
start: they reach stderr, the log and the launcher, so they carry the
exception class and only the first line of its message, cut before any
``DETAIL:`` (PostgreSQL puts row values and key data there). MySQL and MariaDB put the value in the
first line (``Duplicate entry '<value>' for key '<key>'``): the value is cut, the key name stays.
"""

import re

__all__ = ["short_error", "short_stderr"]

DETAIL_MARKER = "DETAIL:"
TRACEBACK_START = "Traceback (most recent call last):"
MAX_REASON_LENGTH = 300

# Greedy up to the LAST "' for key", so a value holding quotes is removed whole.
_DUPLICATE_ENTRY = re.compile(r"(Duplicate entry )\\?'.*' (for key)", re.DOTALL)
_DUPLICATE_ENTRY_OPEN = re.compile(r"(Duplicate entry) \\?'.*", re.DOTALL)
_STDERR_ERROR_PREFIXES = ("CommandError: ", "SystemCheckError: ")


def _cut_details(text: str) -> str:
    """The first line of *text* with the database's row values removed (#331).

    The cut runs over the whole text before the first line is taken, so a value that
    holds a newline cannot leave a piece of itself behind.
    """
    text = text.split(DETAIL_MARKER, 1)[0]
    text = _DUPLICATE_ENTRY.sub(r"\1\2", text)
    text = _DUPLICATE_ENTRY_OPEN.sub(r"\1", text)
    lines = text.strip().splitlines()
    return lines[0].strip() if lines else ""


def short_error(exc: BaseException) -> str:
    """``"<ExceptionClass>: <first line, before DETAIL:>"``, or just the class name."""
    first = _cut_details(str(exc))
    name = type(exc).__name__
    return f"{name}: {first}" if first else name


def _exception_text(text: str) -> str:
    """The text from the final exception line of the last traceback on, or ``""``."""
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if line == TRACEBACK_START]
    if starts:
        for i in range(starts[-1] + 1, len(lines)):
            if lines[i].strip() and not lines[i][0].isspace():
                return "\n".join(lines[i:])
        return ""
    for i, line in enumerate(lines):
        if line.startswith(_STDERR_ERROR_PREFIXES):
            return "\n".join(lines[i:])
    return ""


def short_stderr(text: str) -> str:
    """One short line for a failed child's stderr (#331), or ``""`` when none can be trusted.

    Uses the traceback's structure: the first unindented line after the last
    ``Traceback (most recent call last):`` is the exception line. Without a traceback only
    a line starting ``CommandError: `` or ``SystemCheckError: `` counts. The line is cut
    like ``short_error`` and capped at 300 characters; the caller prints the exit status
    when this returns an empty string.
    """
    return _cut_details(_exception_text(text))[:MAX_REASON_LENGTH]

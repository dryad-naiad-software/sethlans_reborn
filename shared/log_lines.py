# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Log lines as the Logs page shows them: their shape, limits and masking (#895).

A line is ``{"at": <UTC, ISO 8601, ends in Z> or None, "level": <a name of LEVELS> or None, "text": <str>}``. A
traceback is one line whose text holds line breaks. A list of lines is oldest first; when it is too long, the
newest win.

The machine that reads its log and the manager that receives it use the same functions, so both mask and both keep
to the same limits. :mod:`shared.log_tail` reads the lines from a file.
"""
import json
import re
from datetime import datetime

from shared.log_masking import mask, readable

MAX_LINES = 700
MAX_JSON_BYTES = 96 * 1024
MAX_TEXT = 1000
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

# A long text keeps its start (what happened) and its end (a traceback ends with the error itself).
_GAP = "\n[...]\n"
_HEAD = 300
_AT = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", re.ASCII)


def clean_text(text: str) -> str:
    """``text`` masked, without control characters, and then cut to ``MAX_TEXT`` characters."""
    text = text.encode("utf-8", "replace").decode("utf-8")  # half a surrogate pair is no text a database takes
    text = mask(readable(text))
    if len(text) <= MAX_TEXT:
        return text
    return text[:_HEAD] + _GAP + text[-(MAX_TEXT - _HEAD - len(_GAP)):]


def json_size(line: dict) -> int:
    """The bytes ``line`` takes in a JSON list, its separator included."""
    return len(json.dumps(line)) + 2


def newest_that_fit(newest_first) -> tuple[list, bool]:
    """Clean lines until a limit is reached; return them oldest first, and whether any were left out.

    ``newest_first`` may be a generator: nothing beyond the limits is asked for.
    """
    kept, size = [], 0
    for line in newest_first:
        line = {"at": line["at"], "level": line["level"], "text": clean_text(line["text"])}
        size += json_size(line)
        if len(kept) == MAX_LINES or size > MAX_JSON_BYTES:
            return kept[::-1], True
        kept.append(line)
    return kept[::-1], False


def _is_time(value) -> bool:
    if not isinstance(value, str) or not _AT.fullmatch(value):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _check_line(line) -> None:
    if not isinstance(line, dict) or line.keys() != {"at", "level", "text"}:
        raise ValueError("Each line must be an object with at, level and text.")
    if line["at"] is not None and not _is_time(line["at"]):
        raise ValueError("at must be null or a UTC time that ends in Z.")
    if line["level"] is not None and line["level"] not in LEVELS:
        raise ValueError(f"level must be null or one of {', '.join(LEVELS)}.")
    if not isinstance(line["text"], str) or len(line["text"]) > MAX_TEXT:
        raise ValueError(f"text must be a string of at most {MAX_TEXT} characters.")


def check_lines(lines) -> None:
    """Raise ``ValueError`` with one sentence unless ``lines`` has the shape and size of a list of lines."""
    if not isinstance(lines, list) or len(lines) > MAX_LINES:
        raise ValueError(f"lines must be a list of at most {MAX_LINES} lines.")
    size = 0
    for line in lines:
        _check_line(line)
        size += json_size(line)
    if size > MAX_JSON_BYTES:
        raise ValueError(f"lines must take at most {MAX_JSON_BYTES} bytes of JSON.")

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What Blender wrote during a graphics card detection, for the worker's log (#827).

``last_lines`` makes program output safe to log: the last few lines, each cut
to a length, without control characters or terminal colour codes.

- A failed detection: ``log_failure`` logs them at WARNING.
- A detection that worked: ``remember`` keeps them, and ``log_not_offered``
  logs them at WARNING when Blender does not offer the cards of the system.
  The card list is joined again at every page refresh, so the same lines for
  the same cards are logged once; other lines or other cards are news.

Blender 5 writes its own warnings and errors to stdout, among its normal
output, so the lines there that say WARNING, ERROR or FATAL count too.

They stay in the worker's own log: Blender's output can hold paths, so it is
never part of a card's note or of anything sent to the manager. Any thread may
call; ``_lock`` is a leaf and is not held while logging.
"""
import logging
import re
import threading
from typing import Iterable, List, Tuple

logger = logging.getLogger(__name__)

MAX_LINES = 12
MAX_LINE_CHARS = 300
_MAX_REMEMBERED = 32
_TAIL_CHARS = 64 * 1024  # no more than this of an output is looked at

_COLOUR_CODE = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]')
# Times that differ at every run: those of detect_gpus.py and of Blender's own log.
_TIME = re.compile(r'^(\[\d{4}-\d\d-\d\d [\d:,.]+\]|\d\d:\d\d(:\d\d)?\.\d+)\s+')
_PROGRESS = re.compile(r'^\[(DEBUG|INFO)\] \[detect_gpus\] ')  # detect_gpus.py telling where it is
_FAULT = re.compile(r'\b(WARNING|ERROR|FATAL)\b')
_ADDRESS = re.compile(r'0x[0-9a-fA-F]+')

_lock = threading.Lock()
_remembered: Tuple[str, ...] = ()  # of the last detection that worked
_logged = set()                    # what log_not_offered logged: (cards, lines)


def _lines(output, progress: bool = True) -> List[str]:
    """The lines at the end of ``output`` (text, or bytes after a timeout) that say something, as printable ASCII.

    ``progress=False`` leaves out what ``detect_gpus.py`` reports about itself.
    """
    if isinstance(output, bytes):
        output = output.decode('utf-8', errors='replace')
    if not isinstance(output, str):
        return []
    lines = []
    for raw in output[-_TAIL_CHARS:].splitlines():
        text = ''.join(ch if ch.isprintable() else ' ' for ch in _COLOUR_CODE.sub('', raw)).strip()
        text = _TIME.sub('', text)
        if text and (progress or not _PROGRESS.match(text)):
            lines.append(text.encode('ascii', 'backslashreplace').decode('ascii')[:MAX_LINE_CHARS])
    return lines


def last_lines(stdout, stderr, progress: bool = True) -> Tuple[str, ...]:
    """The last faults in ``stdout``, then the last lines of ``stderr``: at most ``MAX_LINES``, half of them faults.

    The device list is no fault, whatever a card is called.
    """
    faults = [line for line in _lines(stdout) if _FAULT.search(line) and not (line[0] == '[' and line[-1] == ']')]
    faults = faults[-(MAX_LINES // 2):]
    others = [line for line in _lines(stderr, progress) if line not in faults]
    return tuple(faults + others[-(MAX_LINES - len(faults)):])


def _block(lines: Iterable[str]) -> str:
    return ''.join(f'\n  | {line}' for line in lines)  # marked, so no line can pass for one of the worker's


def log_failure(reason: str, stdout, stderr) -> None:
    """Log what Blender wrote before a detection failed: its errors, and its normal output when stderr is empty."""
    lines = last_lines(stdout, stderr if _lines(stderr) else stdout)
    if lines:
        logger.warning("The graphics card detection failed (%s). The last lines Blender wrote:%s", reason, _block(lines))
    else:
        logger.warning("The graphics card detection failed (%s). Blender wrote nothing.", reason)


def remember(stdout, stderr) -> None:
    """Keep what Blender wrote about its faults in a detection that worked."""
    global _remembered
    lines = last_lines(stdout, stderr, progress=False)
    with _lock:
        _remembered = lines


def log_not_offered(keys: Iterable[str]) -> None:
    """Log the remembered lines for the cards ``keys`` Blender does not offer; the same ones only once."""
    keys = tuple(keys)
    with _lock:
        lines = _remembered
        news = (keys, tuple(_ADDRESS.sub('0x', line) for line in lines))
        if not keys or not lines or news in _logged:
            return
        if len(_logged) >= _MAX_REMEMBERED:
            _logged.clear()
        _logged.add(news)
    logger.warning("Blender does not offer %s. The last lines it wrote when it listed the graphics cards:%s",
                   ', '.join(keys), _block(lines))


def reset_for_tests() -> None:
    """Forget the remembered and the logged lines. Test-only hook."""
    global _remembered
    with _lock:
        _remembered = ()
        _logged.clear()

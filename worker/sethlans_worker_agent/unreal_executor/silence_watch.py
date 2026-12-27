# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A render that says nothing but keeps its processor busy (#756 UL-HANG-1, UL-HANG-2).

The no-progress rule (``runner_state``) ends a silent render whose processes
are idle, on any card, without a look at the system log. When a card stops
answering, Unreal's threads may spin instead, and that rule cannot fire. For
that case ``SilenceWatch`` has the kernel log read **once per silence**. A
silence is the time since the last log line that counts (``is_progress``) and
the last new file in the output folder.

``check`` is called on every tick and gives the text about the card, or ``''``:

* processes busy: the first time the silence is as long as the no-progress
  rule asks, the log is read; a lasting fault gives the text, and the render
  is ended with it. Without one the render goes on to its time limit, and the
  log is not read again before a new line or file has ended this silence;
* processes idle: the no-progress rule ends the render anyway. The log is
  read once more, only to word the reason;
* not known yet, or no silence: nothing.

``for_launch`` gives no watch at all on a system without a kernel log command
and for a start without a card. Used by the job thread only. A look takes at
most ``kernel_log.TIMEOUT_SECONDS`` plus its bounded end, and ends early when
the job is stopped.
"""
import logging
import os
import re
from typing import Callable, Iterable, Mapping, Optional, Sequence

from sethlans_worker_agent.cards.identity import key_address
from sethlans_worker_agent.project_archive import fs_safe
from sethlans_worker_agent.unreal_executor.card_fault import FaultReader

logger = logging.getLogger(__name__)

CHECK_SECONDS = 10.0
CARD_STOPPED = "The graphics card stopped answering (driver report: {fault})."

# UE repeats this on its own while nothing moves (UnixPlatformMisc.cpp, GetDiskTotalAndFreeSpace).
_NOT_PROGRESS = re.compile(r"(?:\[[^\]]{0,40}\]){0,2}LogCore: Warning: Unable to statfs\('")


def is_progress(line: str) -> bool:
    """False for a line that a stuck Unreal still writes."""
    return _NOT_PROGRESS.match(line) is None


class OutputFiles:
    """When the number of files directly in the output folder last grew."""

    def __init__(self, folder, started: float):
        self._folder = folder
        self._count = 0
        self._checked_at: Optional[float] = None
        self._logged = False
        self.grew_at = started

    def _files(self) -> Optional[int]:
        try:
            with os.scandir(fs_safe.long_path(self._folder)) as entries:
                return sum(1 for entry in entries if entry.is_file(follow_symlinks=False))
        except FileNotFoundError:
            return 0
        except OSError as exc:
            if not self._logged:
                self._logged = True
                logger.warning("Could not count the render's output files: %s", exc)
            return None

    def tick(self, now: float) -> None:
        if self._folder is None or (self._checked_at is not None and now - self._checked_at < CHECK_SECONDS):
            return
        self._checked_at = now
        count = self._files()
        if count is None:
            self.grew_at = now  # cannot be told: never take it for silence
            return
        if count > self._count:
            self.grew_at = now
        self._count = count


class SilenceWatch:
    """One launch. ``output_folder`` is ``None`` for a start that writes no pictures."""

    def __init__(self, hang_s: float, started: float, reader: FaultReader, output_folder=None):
        self._hang_s = hang_s
        self._reader = reader
        self._files = OutputFiles(output_folder, started)
        self._read_for: Optional[float] = None  # the start of the silence the log was last read for

    def check(self, now: float, last_line: float, idle: Optional[bool], pids: Iterable[int]) -> str:
        """``idle``: whether the processes stand still, or ``None`` when it was not asked or is not known yet."""
        self._files.tick(now)
        silent_since = max(last_line, self._files.grew_at)
        if idle is None:
            return ''
        if not idle and (now - silent_since < self._hang_s or self._read_for == silent_since):
            return ''
        self._read_for = silent_since
        fault = self._reader.fault(pids, silent_since)
        return CARD_STOPPED.format(fault=fault) if fault else ''


def for_launch(command: Sequence[str], env: Mapping[str, str], card_key: Optional[str], started: float, hang_s: float,
               stop_asked: Callable[[], bool], output_folder=None) -> Optional[SilenceWatch]:
    """The watch of one start, or ``None`` when no kernel log could say anything about it."""
    address = key_address(card_key)
    if not command or address is None:
        return None
    return SilenceWatch(hang_s, started, FaultReader(command, env, address[:3], started, stop_asked), output_folder)

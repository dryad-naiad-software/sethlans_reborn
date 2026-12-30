# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A render that says nothing: did its graphics card stop answering (#756 UL-HANG-1, UL-HANG-2, #842)?

The no-progress rule (``runner_state``) ends a silent render whose processes
are idle, on any card, without a look at the system log. When a card stops
answering, Unreal's threads may spin instead, and that rule cannot fire. For
that case ``SilenceWatch`` has the kernel log read, a few times per silence. A
silence is the time since the last log line that counts (``is_progress``) and
the last new file in the output folder.

``check`` is called on every tick and gives the driver's fault, or ``''``:

* before the silence is as long as the no-progress rule asks: the log is read
  after ``FIRST_LOOK_SECONDS`` and each time the silence has doubled. A healthy
  render can be silent that long, and a driver may still be bringing its card back, so
  only a fault that cannot be a recovery in progress is given (``card_fault.Standing``). One that may be
  is asked for again ``FIRST_LOOK_SECONDS`` later;
* processes busy: the first time the silence is as long as the no-progress
  rule asks, the log is read; a fault that still stands is given. Without one
  the render goes on to its time limit, and the log is not read again before a
  new line or file has ended this silence;
* processes idle: the no-progress rule ends the render anyway. The log is
  read once more, only to word the reason;
* not known yet at that length: nothing.

The render is ended with a fault that is given.

``for_launch`` gives no watch at all on a system without a kernel log command
and for a start without a card. Used by the job thread only. A look takes at
most ``kernel_log.TIMEOUT_SECONDS`` (an early one ``card_fault.EARLY_TIMEOUT_SECONDS``) plus the
bounded end of the program, and ends early when the job is stopped.
"""
import logging
import os
import re
from typing import Callable, Iterable, Mapping, Optional, Sequence

from sethlans_worker_agent.cards.identity import key_address
from sethlans_worker_agent.project_archive import fs_safe
from sethlans_worker_agent.unreal_executor.card_fault import FaultReader, Standing

logger = logging.getLogger(__name__)

CHECK_SECONDS = 10.0
FIRST_LOOK_SECONDS = 60.0  # of silence, before the log is read for the first time (#842)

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
        self.since = started  # the start of this silence
        self._next_look = started + FIRST_LOOK_SECONDS
        self._before: Optional[Standing] = None  # what the last early look of this silence found
        self._read_late = False                  # the look after the whole limit was made

    def _follow(self, now: float, last_line: float) -> None:
        self._files.tick(now)
        since = max(last_line, self._files.grew_at)
        if since != self.since:
            self.since, self._next_look = since, since + FIRST_LOOK_SECONDS
            self._before, self._read_late = None, False

    def _early(self, now: float, pids: Iterable[int]) -> str:
        """A look before the whole limit, when one is due."""
        if now < self._next_look:
            return ''
        found, before = self._reader.standing(pids, self.since), self._before
        self._before = found
        if found is not None and found.lasts(before):
            return found.fault
        after = FIRST_LOOK_SECONDS
        while self.since + after <= now:
            after *= 2
        self._next_look = self.since + after if found is None else now + FIRST_LOOK_SECONDS
        return ''

    def check(self, now: float, last_line: float, idle: Optional[bool], pids: Iterable[int]) -> str:
        """``idle``: whether the processes stand still, or ``None`` when it was not asked or is not known yet."""
        self._follow(now, last_line)
        if not idle and now - self.since < self._hang_s:
            return self._early(now, pids)
        if idle is None or (not idle and self._read_late):
            return ''
        self._read_late = True
        return self._reader.fault(pids, self.since)


def for_launch(command: Sequence[str], env: Mapping[str, str], card_key: Optional[str], started: float, hang_s: float,
               stop_asked: Callable[[], bool], output_folder=None) -> Optional[SilenceWatch]:
    """The watch of one start, or ``None`` when no kernel log could say anything about it."""
    address = key_address(card_key)
    if not command or address is None:
        return None
    return SilenceWatch(hang_s, started, FaultReader(command, env, address[:3], started, stop_asked), output_folder)

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Programs a person started while a render runs (FR-4a, FR-4b, #705).

A program counts only if it was not there when the render began and is not
the worker's own:

* **Not there before:** a process is told by its PID and start time
  (psutil's equality), so a program on a reused PID is a new one. A program
  that was open already says nothing about a person; the input check sees
  one who uses it.
* **Not the worker's own:** nothing below the worker's process counts, so
  another render of this worker (Blender or Unreal, each started directly by
  the worker) and what it starts never does.

A process that ends while it is looked at, or cannot be read, does not count.
"""
import logging
import os
import re
from typing import Iterable, Optional, Sequence, Set

import psutil

from sethlans_worker_agent.idle_detection.contention import nvidia_compute_pids
from sethlans_worker_agent.utils.process_scan import fresh_processes

logger = logging.getLogger(__name__)

# Linux name service: "systemd-resolved" (also cut to "systemd-resolve") and its tool are not DaVinci Resolve.
_SYSTEM_PREFIXES = ('systemd-', 'resolvectl')

# Valid pattern for creative app names (FR-4b validation).
_APP_NAME_RE = re.compile(r"^[a-zA-Z0-9._-]+$")


def _is_own(proc: psutil.Process) -> bool:
    """True when ``proc`` is below the worker's own process."""
    worker = os.getpid()
    return any(parent.pid == worker for parent in proc.parents())


def _processes(pids: Iterable[int]) -> Set[psutil.Process]:
    found = set()
    for pid in pids:
        try:
            found.add(psutil.Process(pid))
        except (psutil.Error, OSError):
            continue
    return found


class StartedPrograms:
    """What was started since ``note_running()``. Used by one monitor; not thread-safe."""

    def __init__(self, art_programs: Sequence[str]):
        self._art_programs = art_programs  # lower case
        self._running_before: Optional[Set[psutil.Process]] = None
        self._on_card_before: Optional[Set[psutil.Process]] = None

    def note_running(self) -> None:
        """Remember every running process: those do not count."""
        if self._art_programs:
            self._running_before = set(fresh_processes())

    def art_program(self) -> Optional[str]:
        """The name of an art program started since, else None."""
        if not self._art_programs:
            return None
        if self._running_before is None:  # noting them failed at the start
            self.note_running()
            return None
        for proc in fresh_processes():
            if proc in self._running_before:
                continue
            try:
                name = proc.name() or ''
                if self._is_art_program(name) and not _is_own(proc):
                    return name
            except (psutil.Error, OSError):
                continue
        return None

    def _is_art_program(self, name: str) -> bool:
        """Any configured name inside the process name; case and spaces ("Cinema 4D.exe") do not matter."""
        name = ''.join(name.lower().split())
        return not name.startswith(_SYSTEM_PREFIXES) and any(program in name for program in self._art_programs)

    def note_on_card(self) -> None:
        """Remember what computes on an NVIDIA card, once; tried again at the next look when it cannot be read."""
        if self._on_card_before is None:
            pids = nvidia_compute_pids()
            if pids is not None:
                self._on_card_before = _processes(pids)

    def card_program(self) -> bool:
        """True when a program began to compute on an NVIDIA card since ``note_on_card()`` (Linux only)."""
        if self._on_card_before is None:
            return False
        for proc in _processes(nvidia_compute_pids() or ()) - self._on_card_before:
            try:
                if not _is_own(proc):
                    return True
            except (psutil.Error, OSError):
                continue
        return False


def validated_names(raw_list):
    """Validate and normalize creative app names (FR-4b)."""
    if not raw_list:
        return []
    validated = []
    for name in raw_list:
        name = str(name).strip()
        if not name:
            continue
        if not _APP_NAME_RE.match(name):
            logger.warning(
                "Rejecting creative_app_names entry %r: "
                "contains characters outside [a-zA-Z0-9._-].",
                name,
            )
            continue
        validated.append(name.lower())
    return validated

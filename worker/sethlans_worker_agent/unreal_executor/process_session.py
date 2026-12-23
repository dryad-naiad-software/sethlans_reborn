# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The members of the launched process's session (POSIX clean-up, issue #627).

The launch uses ``start_new_session=True``, so the root's PID is the session ID
of everything it started that did not leave the session, also of a child whose
parent ended before any snapshot of the tree. Windows has no ``os.getsid`` and
uses the Job Object instead: ``RootSession.note`` answers None there.

The system does not give a PID away while a session with that ID has members,
but may once the session is empty. So a session counts as ours only while
nothing with another create time holds the root's PID. Its members need no
start-time test of their own: that would hide a real child on macOS after the
clock was set back.
"""
import logging
import os
from typing import Callable, Iterable, List, Optional

import psutil

logger = logging.getLogger(__name__)


class RootSession:

    def __init__(self, root_pid: int, root_ctime: float, getsid: Callable[[int], int],
                 process_factory: Callable = psutil.Process):
        self.root_pid, self.root_ctime = root_pid, root_ctime
        self._getsid = getsid
        self._factory = process_factory

    @classmethod
    def note(cls, root_pid: int, process_factory: Callable = psutil.Process) -> Optional['RootSession']:
        """Call right after the launch, while the ``Popen`` is unreaped, so the PID is still the root's."""
        getsid = getattr(os, 'getsid', None)  # POSIX only
        if getsid is None:
            return None
        try:
            ctime = process_factory(root_pid).create_time()
        except (psutil.Error, OSError) as exc:
            logger.warning("Could not read the start time of process %s (%s); its session is not searched.",
                           root_pid, type(exc).__name__)
            return None
        return cls(root_pid, ctime, getsid, process_factory)

    def members(self, procs: Iterable) -> List:
        """Those of ``procs`` in the root's session; none when that session may be a stranger's."""
        found = [proc for proc in procs if self._is_member(proc)]
        # Looked at after the scan, so a stranger that took the PID during it is seen too.
        return [] if self._taken_over() else found

    def _is_member(self, proc) -> bool:
        if proc.pid == os.getpid():
            return False
        try:
            return self._getsid(proc.pid) == self.root_pid
        except (psutil.Error, OSError):  # gone, or may not be asked
            return False

    def _taken_over(self) -> bool:
        """True unless the root's PID is free or still the root's; unreadable is a doubt."""
        try:
            return self._factory(self.root_pid).create_time() != self.root_ctime
        except psutil.ZombieProcess:  # a NoSuchProcess subclass, but something holds the PID
            return True
        except psutil.NoSuchProcess:
            return False
        except (psutil.Error, OSError):
            return True


def with_members(procs: Iterable, session: Optional[RootSession], process_iter: Callable) -> List:
    """``procs``, then the session members they do not hold (compared by (pid, create_time))."""
    procs = list(procs)
    if session is None:
        return procs
    return procs + [proc for proc in session.members(process_iter()) if proc not in procs]

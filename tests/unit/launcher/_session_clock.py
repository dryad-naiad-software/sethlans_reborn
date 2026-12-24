# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A clock that only waits move, and processes that live by it (issue #690)."""

import subprocess


class SessionClock:
    """``at(when, action)`` runs ``action`` once a wait passes ``when``."""

    def __init__(self):
        self.now = 1000.0
        self._due = []

    def monotonic(self):
        return self.now

    def at(self, when, action):
        self._due.append((when, action))

    def wait(self, seconds):
        self.now += seconds
        due, self._due = [d for d in self._due if d[0] <= self.now], [d for d in self._due if d[0] > self.now]
        for _when, action in due:
            action()


class ClockedProc:
    """A child that ends ``stops_after`` seconds after it was asked (``None``: never); ``events`` gets
    what is done to it, with the time."""

    def __init__(self, clock, name, events, stops_after=None, pid=1):
        self.clock, self.name, self.events, self.stops_after, self.pid = clock, name, events, stops_after, pid
        self.returncode = None
        self.ends_at = None

    def poll(self):
        if self.returncode is None and self.ends_at is not None and self.clock.now >= self.ends_at:
            self.returncode = 0
        return self.returncode

    def wait(self, timeout=None):
        if self.poll() is None:
            self.clock.wait(timeout)
        if self.poll() is None:
            raise subprocess.TimeoutExpired(self.name, timeout)
        return self.returncode

    def terminate(self):
        self.events.append(("ask", self.name, self.clock.now))
        if self.stops_after is not None:
            self.ends_at = self.clock.now + self.stops_after

    def kill(self):
        self.events.append(("kill", self.name, self.clock.now))
        self.returncode = -9

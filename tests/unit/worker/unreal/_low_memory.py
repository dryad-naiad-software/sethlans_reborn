# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fakes for the main memory tests of two Unreal jobs (#803): one clock, a ledger and settable readers."""
from sethlans_worker_agent.unreal_executor import memory_watch, reserve_local
from sethlans_worker_agent.unreal_executor.ram_ledger import RamLedger

PLENTY = 1 << 20
SETTINGS = reserve_local.RamSettings(ram_reserve_mb=4096, commit_reserve_mb=8192, default_ws_mb=16384,
                                     default_commit_mb=32768, blender_mb=4096)


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class Memory:
    """The computer's free memory; an exception as a figure is raised."""

    def __init__(self, ram=PLENTY, commit=PLENTY):
        self.ram, self.commit = ram, commit

    @staticmethod
    def _give(value):
        if isinstance(value, Exception):
            raise value
        return value

    def readers(self):
        return reserve_local.RamReaders(lambda: self._give(self.ram), lambda: self._give(self.commit))


class Pair:
    """Two registered claims, ``older`` and ``younger``, both in a launch."""

    def __init__(self, clock=None, claims=('older', 'younger')):
        self.clock = clock or Clock()
        self.ledger, self.memory = RamLedger(self.clock), Memory()
        for claim in claims:
            self.ledger.register(claim, 1, 1)
            self.ledger.launch_started(claim)

    def watch(self, claim='younger', settings=SETTINGS):
        return memory_watch.MemoryWatch(self.ledger, claim, self.memory.readers(), settings)

    def publish(self, *claims):
        for claim in claims:
            self.ledger.publish(claim, 1, 1)

    def rounds(self, watch, seconds, publishing=('older', 'younger')):
        """Ask ``watch`` once a second; the first answer and the seconds it took, or ``('', seconds)``."""
        for second in range(seconds):
            self.publish(*publishing)
            message = watch.low(self.clock.now)
            if message:
                return message, second
            self.clock.now += 1.0
        return '', seconds

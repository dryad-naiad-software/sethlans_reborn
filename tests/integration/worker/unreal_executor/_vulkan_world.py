# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A machine whose Unreal cards are numbered by Vulkan, for the tests with the fake engine on Windows.

The rules are Linux's (card switches, log token, card map, both proofs); the
folders stay this system's, so that the harness and its Job Objects can run
it. A small program stands in for the map child, and the memory figures per
process are made up for the real processes of the fake engine.
"""
import dataclasses
import json
import sys

import psutil

from sethlans_worker_agent.cards import store, vulkan_map, vulkan_map_child
from sethlans_worker_agent.cards.identity import key_address
from sethlans_worker_agent.gpu_memory.types import Asked
from sethlans_worker_agent.unreal_executor import system_table, vram
from tests.integration.worker.unreal_executor._two_cards import (
    FIRST, JOB_DELTA_MB, SECOND, TwoCardHarness, TwoCardSampler, raw_reading, with_kinds)

# Vulkan's order here: the second card, a software device, the first card (which the job is given).
DEVICES = [[0x1002, 0x7448, 0x6802004], [0x10005, 0, 1], [0x1002, 0x7448, 0x6802004]]
KEYS = [SECOND.key, None, FIRST.key]
CHILD = '''import json, os, sys
with open({seen!r}, 'a') as f:
    f.write(json.dumps([os.getcwd(), os.environ.get('LOCALAPPDATA')]) + '\\n')
print({answer!r})
'''


def linux_rules(monkeypatch, **changes) -> None:
    """Linux's rules with the paths and programs of Windows, on Windows."""
    linux = system_table.LINUX
    monkeypatch.setitem(system_table.RECORDS, 'win32', dataclasses.replace(
        system_table.WINDOWS, name=linux.name, label=linux.label, start_flags=linux.start_flags,
        card_flags=linux.card_flags, vulkan_cards=True, engine_settings=linux.engine_settings, **changes))


class Sampler(TwoCardSampler):
    """Each process of the fake engine holds ``use[card]`` MB."""
    use: dict = {}

    def reading(self):
        pids = [p.pid for p in psutil.process_iter(['exe']) if (p.info.get('exe') or '').lower() == self.exe]
        keys = (FIRST.key, SECOND.key)
        raw = dataclasses.replace(raw_reading({FIRST.key: FIRST.idle_mb + JOB_DELTA_MB} if pids else {}),
                                  per_pid={key: {pid: self.use.get(key, 0) for pid in pids} for key in keys},
                                  asked=Asked(keys, frozenset(pids)))
        return with_kinds(vram.take_reading(0, read=lambda _pids: raw, cards=lambda: frozenset(
            {(0, 0x0A, 0, 0), (0, 0x2C, 0, 0)})))


class World:

    def __init__(self, tmp_path, monkeypatch, use, harness=TwoCardHarness, windows_values=False, kernel_log=(), opts=None,
                 **vulkan):
        linux_rules(monkeypatch, needs_windows_values=windows_values, kernel_log=kernel_log)
        self.maps = tmp_path / 'maps.txt'
        answer = json.dumps({'schema': vulkan_map_child.SCHEMA, 'bundled': [], 'devices': [
            {'index': n, 'pci': key and list(key_address(key)), 'vendor_id': ids[0], 'device_id': ids[1], 'type': 2,
             'name': 'Example Graphics 20G (RADV)', 'driver_id': 3, 'driver_version': ids[2], 'driver_info': 'Mesa 26.2.4'}
            for n, (key, ids) in enumerate(zip(KEYS, DEVICES))]})
        child = tmp_path / 'map_child.py'
        child.write_text(CHILD.format(seen=str(self.maps), answer=answer), encoding='utf-8')
        monkeypatch.setattr(vulkan_map, 'map_command', lambda: [sys.executable, '-I', str(child)])
        self.alerts = []
        monkeypatch.setattr(store, 'add_alert', lambda *args: self.alerts.append(args) or True)
        self.h = harness(tmp_path, monkeypatch, opts={
            'vulkan': {'devices': DEVICES, **vulkan}, 'after_chosen_sleep': 2.2, 'render_sleep': 0, **(opts or {})})
        self.h.sampler = Sampler(self.h.exe, self.h.job_key, None)
        self.h.sampler.use = use

    def run(self, job):
        reservation = self.h.executor.try_reserve(job)
        assert reservation is not None and reservation.gate.card_key == FIRST.key
        return self.h.run(job, reservation)

    def logs(self):
        return {path.name for path in next(self.h.cache.layout.j.iterdir()).joinpath('logs').iterdir()}


RIGHT = {FIRST.key: 2000, SECOND.key: 4}   # each process of the job on its card

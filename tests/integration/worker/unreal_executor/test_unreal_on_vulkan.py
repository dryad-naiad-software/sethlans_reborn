# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A render whose cards are numbered by Vulkan, end to end with the fake engine (UL-CARD-2 to UL-CARD-7).

The rules are Linux's (card switches, log token, card map, both proofs); the
folders stay this system's, so that the harness and its Job Objects can run
it. A small program stands in for the map child, and the memory figures per
process are made up for the real processes of the fake engine.
"""
import dataclasses
import json
import sys

import psutil
import pytest

from sethlans_worker_agent.cards import store, unreal_cards, vulkan_map, vulkan_map_child, vulkan_state
from sethlans_worker_agent.cards.identity import key_address
from sethlans_worker_agent.gpu_memory.types import Asked
from sethlans_worker_agent.unreal_executor import adapter_log, refused_projects, system_table, vram
from tests.integration.worker.unreal_executor._harness import summary
from tests.integration.worker.unreal_executor._two_cards import (
    FIRST, JOB_DELTA_MB, SECOND, TwoCardHarness, TwoCardSampler, raw_reading, with_kinds)

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Job Objects, Windows command lines')

# Vulkan's order here: the second card, a software device, the first card (which the job is given).
DEVICES = [[0x1002, 0x7448, 0x6802004], [0x10005, 0, 1], [0x1002, 0x7448, 0x6802004]]
KEYS = [SECOND.key, None, FIRST.key]
CHILD = '''import json, os, sys
with open({seen!r}, 'a') as f:
    f.write(json.dumps([os.getcwd(), os.environ.get('LOCALAPPDATA')]) + '\\n')
print({answer!r})
'''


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

    def __init__(self, tmp_path, monkeypatch, use, **vulkan):
        windows, linux = system_table.WINDOWS, system_table.LINUX
        monkeypatch.setitem(system_table.RECORDS, 'win32', dataclasses.replace(
            windows, name='linux', label='Linux', start_flags=linux.start_flags, card_flags=linux.card_flags,
            vulkan_cards=True, engine_settings=linux.engine_settings))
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
        self.h = TwoCardHarness(tmp_path, monkeypatch, opts={
            'vulkan': {'devices': DEVICES, **vulkan}, 'after_chosen_sleep': 2.2, 'render_sleep': 0})
        self.h.sampler = Sampler(self.h.exe, self.h.job_key, None)
        self.h.sampler.use = use

    def run(self, job):
        reservation = self.h.executor.try_reserve(job)
        assert reservation is not None and reservation.gate.card_key == FIRST.key
        return self.h.run(job, reservation)

    def logs(self):
        return {path.name for path in next(self.h.cache.layout.j.iterdir()).joinpath('logs').iterdir()}


@pytest.fixture(autouse=True)
def _clean():
    unreal_cards.reset_for_tests()
    adapter_log.reset_for_tests()
    yield
    unreal_cards.reset_for_tests()
    adapter_log.reset_for_tests()


RIGHT = {FIRST.key: 2000, SECOND.key: 4}


def test_the_right_card_is_asked_for_at_every_start_and_proven(tmp_path, monkeypatch):
    """UL-CARD-2, UL-CARD-6: each start gets the number of its own map; the summary carries the proof."""
    world = World(tmp_path, monkeypatch, RIGHT)
    result = world.run(world.h.job(31))
    assert result.success and not result.released, result.error_message
    for name in ('warmup.1.log', 'render.1.log'):
        assert 'Using device at index 2 of 3' in world.h.log(name)
    maps = [json.loads(line) for line in world.maps.read_text().splitlines()]
    assert len(maps) == 2 and all('ueprofile' in folder for _cwd, folder in maps)
    done = summary(result)
    assert (done['card_key'], done['card_proof']) == (FIRST.key, 'log+memory')
    assert world.h.manager.uploads and not world.alerts and not vulkan_state.why_not(FIRST.key)


@pytest.mark.parametrize('use, vulkan, words', [
    (RIGHT, {'says': 0}, 'adapter 0 of 3'),
    (RIGHT, {'silent': True}, 'adapter unknown'),
    ({FIRST.key: 4, SECOND.key: 2000}, {}, '0000:2c:00.0'),
], ids=['wrong number', 'no lines', 'memory on the other card'])
def test_a_start_on_another_card_ends_the_job(tmp_path, monkeypatch, use, vulkan, words):
    """UL-CARD-4, UL-CARD-6, UL-CARD-7: nothing is delivered, an alert, the project refused, the job handed back."""
    world = World(tmp_path, monkeypatch, use, **vulkan)
    result = world.run(world.h.job(32))
    assert result.released and world.h.manager.releases == [(32, 'local_conflict')] and not world.h.manager.uploads
    alert, = world.alerts
    assert alert[:2] == ('adapter_mismatch', FIRST.key) and words in alert[3]
    assert refused_projects.count(refused_projects.ADAPTER) == 1 and 'render.1.log' not in world.logs()
    assert not vulkan_state.why_not(FIRST.key) and summary(result)['card_proof'] == 'missing'


def test_a_start_without_a_memory_figure_hands_the_job_back_and_the_card_is_out(tmp_path, monkeypatch):
    """UL-CARD-6: no proof, no result; the project is not blamed."""
    world = World(tmp_path, monkeypatch, {})
    result = world.run(world.h.job(33))
    assert result.released and world.h.manager.releases == [(33, 'local_conflict')] and not world.h.manager.uploads
    assert vulkan_state.why_not(FIRST.key) == vulkan_state.UNPROVEN and not vulkan_state.why_not(SECOND.key)
    assert len(world.alerts) == 1 and not refused_projects.count(refused_projects.ADAPTER)


def test_a_memory_test_reports_the_card_and_driver_of_the_map(tmp_path, monkeypatch):
    """UL-CARD-5: the manager gets the driver Vulkan names; Unreal's Vulkan log has none."""
    world = World(tmp_path, monkeypatch, RIGHT)
    result = world.run(world.h.job(34, kind='pilot'))
    assert result.success, result.error_message
    body, = world.h.manager.pilot_bodies
    assert body['gpu']['card_key'] == FIRST.key and body['driver_version'] == 'Mesa-26.2.4'
    assert summary(result)['pilot_adapter'] == 'Example Graphics 20G (RADV)'

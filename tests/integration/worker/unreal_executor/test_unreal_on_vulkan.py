# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A render whose cards are numbered by Vulkan, end to end with the fake engine (UL-CARD-2 to UL-CARD-7).

``_vulkan_world`` is the machine: Linux's rules on Windows.
"""
import json
import sys

import pytest

from sethlans_worker_agent.cards import unreal_cards, vulkan_state
from sethlans_worker_agent.unreal_executor import adapter_log, refused_projects, warmup
from tests.integration.worker.unreal_executor._harness import summary
from tests.integration.worker.unreal_executor._two_cards import FIRST, SECOND
from tests.integration.worker.unreal_executor._vulkan_world import RIGHT, World
from tests.unit.worker.unreal.test_vulkan_failures import CARD_FULL

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Job Objects, Windows command lines')


@pytest.fixture(autouse=True)
def _clean():
    unreal_cards.reset_for_tests()
    adapter_log.reset_for_tests()
    yield
    unreal_cards.reset_for_tests()
    adapter_log.reset_for_tests()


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


def test_a_render_with_its_memory_on_the_other_card_is_ended_at_its_first_file(tmp_path, monkeypatch):
    """UL-CARD-6, UL-CARD-7, #812: the render itself, not its warm-up; Unreal would run on for minutes."""
    monkeypatch.setattr(warmup, 'needs_warmup', lambda *args, **options: False)  # an earlier job warmed the sequence up
    world = World(tmp_path, monkeypatch, {FIRST.key: 4, SECOND.key: 2000}, opts={'frame_sleep': 300})
    result = world.run(world.h.job(37))
    assert result.released and world.h.manager.releases == [(37, 'local_conflict')] and not world.h.manager.uploads
    assert 'warmup.1.log' not in world.logs() and 'Render completed' not in world.h.log('render.1.log')
    alert, = world.alerts
    assert alert[:2] == ('adapter_mismatch', FIRST.key) and '0000:2c:00.0' in alert[3]
    assert refused_projects.count(refused_projects.ADAPTER) == 1
    assert not vulkan_state.why_not(FIRST.key) and summary(result)['card_proof'] == 'missing'


def test_a_second_start_without_a_memory_figure_takes_the_card_out(tmp_path, monkeypatch):
    """UL-CARD-6, #824: no proof, no result, and the job goes back; the project is not blamed, the card only now."""
    world = World(tmp_path, monkeypatch, {})
    assert not vulkan_state.unproven(FIRST.key)     # the start before this one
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


def _full_in(tmp_path, monkeypatch, phase, job_id, streams=False):
    """The job whose start ``phase`` fills its card; its one memory report. The kernel log is never read."""
    world = World(tmp_path, monkeypatch, RIGHT, kernel_log=('no-such-program',),
                  opts={'card_full': {phase: CARD_FULL}, 'streaming_possible': True})
    job = world.h.job(job_id)
    job['unreal_machine_results'][0]['streaming_forced'] = streams
    result = world.run(job)
    assert not result.success and not result.released and not world.h.manager.uploads
    (_job, body), = world.h.manager.memory_reports
    return result, body


@pytest.mark.parametrize('streams', [False, True])
def test_a_render_that_fills_its_card_reports_that_it_does_not_fit(tmp_path, monkeypatch, streams):
    """#782, #787: the manager gets it with the failure, and whether a test with texture streaming is still possible."""
    result, body = _full_in(tmp_path, monkeypatch, 'render', 35, streams)
    assert (body['spilled'], body['spill_cause'], body['streaming_possible']) == (True, 'self', not streams)
    assert (summary(result)['spilled'], summary(result)['spill_cause']) == ('1', 'self')


def test_a_warm_up_that_fills_its_card_reports_no_spill(tmp_path, monkeypatch):
    """#782: a spill belongs to a render start; the manager refuses it without one."""
    _result, body = _full_in(tmp_path, monkeypatch, 'warmup', 36)
    assert (body['render_launched'], body['spilled'], body['streaming_possible']) == (False, None, False)

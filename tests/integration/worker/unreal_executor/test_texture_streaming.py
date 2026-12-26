# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The second memory test with texture streaming on, end to end on the worker (#732): the real executor runs the
fake engine, and the prep parameters, the reported body and the summary are the ones the manager and Unreal get.
"""
import json
import sys

import pytest

from sethlans_worker_agent.unreal_executor import queue_prep
from tests.integration.worker.unreal_executor._harness import Harness, summary

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Job Objects, Windows command lines')

PILOT = {'render_sleep': 4, 'phase_sleep': 4}
REPORTED = ('game_overrides', 'texture_streaming', 'streaming_possible', 'streaming_reserve_mb', 'peak_mb', 'verdict')


def _prep_params(h) -> dict:
    return json.loads((next(h.cache.layout.j.iterdir()) / 'params.json').read_text(encoding='utf-8'))


def test_a_second_test_reports_what_its_capture_shows(tmp_path, monkeypatch):
    """The prep says ``fully_load``; the capture has no streaming pool, so the project kept streaming off."""
    h = Harness(tmp_path, monkeypatch, opts={**PILOT, 'csv_pool': [0, 0]})
    job = h.job(77, kind='pilot')
    job['render_settings']['unreal.force_texture_streaming'] = True
    result = h.execute(job)
    assert result.success and result.released, result.error_message
    body, = h.manager.pilot_bodies
    assert tuple(body[key] for key in REPORTED) == ('preset', 'off', False, 512, 2512, 'fits')
    assert _prep_params(h)['force_texture_streaming'] is True
    s = summary(result)
    assert (s['streaming_forced'], s['texture_streaming'], s['pilot_streaming_reserve_mb']) == ('1', 'off', '512')
    assert queue_prep.IMPLICIT_WARNING not in result.stdout


def test_a_first_test_says_that_a_second_one_could_help(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch, opts={**PILOT, 'streaming_possible': True})
    result = h.execute(h.job(77, kind='pilot'))
    assert result.success, result.error_message
    body, = h.manager.pilot_bodies
    assert tuple(body[key] for key in REPORTED) == ('implicit', 'off', True, 0, 2000, 'fits')
    assert 'force_texture_streaming' not in _prep_params(h) and 'streaming_forced' not in summary(result)


@pytest.mark.parametrize('kind', ['piece', 'audio'])
def test_a_job_on_a_card_that_was_measured_that_way(tmp_path, monkeypatch, kind):
    h = Harness(tmp_path, monkeypatch)
    job = h.piece(78, end=101, lead=0) if kind == 'piece' else h.audio(78, end=149)
    job['unreal_machine_results'][0]['streaming_forced'] = True
    result = h.execute(job)
    assert result.success, result.error_message
    assert _prep_params(h)['force_texture_streaming'] is True and summary(result)['texture_streaming'] == 'fully_load'

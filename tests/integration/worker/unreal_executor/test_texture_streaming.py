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


@pytest.mark.parametrize('value,word', [(0, 'off'), (1, 'fully_load')])
def test_a_second_test_reports_what_its_render_log_shows(tmp_path, monkeypatch, value, word):
    """The prep says ``fully_load``, but a project can keep streaming off. #826: the capture is empty, and the log says
    which it was."""
    h = Harness(tmp_path, monkeypatch, opts={**PILOT, 'streaming_cvar': value})
    job = h.job(77, kind='pilot')
    job['render_settings']['unreal.force_texture_streaming'] = True
    result = h.execute(job)
    assert result.success and result.released, result.error_message
    body, = h.manager.pilot_bodies
    assert tuple(body[key] for key in REPORTED) == ('preset', word, False, 512, 2512, 'fits')
    assert _prep_params(h)['force_texture_streaming'] is True
    s = summary(result)
    assert (s['streaming_forced'], s['texture_streaming'], s['pilot_streaming_reserve_mb']) == ('1', word, '512')
    assert queue_prep.IMPLICIT_WARNING not in result.stdout

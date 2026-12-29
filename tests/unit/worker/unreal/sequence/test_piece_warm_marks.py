# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which later jobs skip their warm-up after a piece's (#802): all of them when the sequence has few shots, else those
whose frames it visited."""
import json
from dataclasses import replace

import pytest

from sethlans_worker_agent.unreal_executor import job_dir, render_check, reserve_local, warmup
from sethlans_worker_agent.unreal_executor.job_flow import UeFlow
from sethlans_worker_agent.unreal_executor.outcomes import JobFailure
from tests.unit.worker.unreal._executor_fakes import params
from tests.unit.worker.unreal.sequence._pieces import audio_params, piece_params
from tests.unit.worker.unreal.sequence.test_audio_flow import _flow as _audio_flow
from tests.unit.worker.unreal.sequence.test_range_flow import _flow


def _piece(start, end, lead=0):
    return piece_params(start=start, end=end, lead=lead, shots=[[1, start, end + 1]])


MANY = {'camera_cut_starts': list(range(0, 1000, 10))}   # 100 shots of 10 frames: too many for one warm-up


def _phases(tmp_path, p, prep=MANY):
    """The phases of one job; every job of a test uses the marker of one slot."""
    flow, runner, job = _flow(tmp_path, p, prep_extra=prep)
    flow.run()
    job_dir.clear_output(job.output)
    return [phase for phase, *_rest in runner.launches]


COLD, WARM = ['prep', 'warmup', 'render'], ['prep', 'render']


def test_one_warm_up_serves_a_sequence_with_few_shots(tmp_path):
    """#802: the first piece warms every shot, so the others do not each wait for a warm-up of their own."""
    few = {'camera_cut_starts': [0, 80, 115, 500]}
    flow, _runner, job = _flow(tmp_path, _piece(100, 129), prep_extra=few)
    flow.warm_up(flow.prep(), 1)
    data = json.loads(job.warmup_params.read_text(encoding='utf-8'))
    assert (data['only_frames'], data['frames']) == (True, [0, 80, 100, 115, 500])
    assert _phases(tmp_path, _piece(600, 629), few) == WARM


def test_a_piece_with_other_frames_warms_up_too(tmp_path):
    """#802: the second piece of the sequence skipped its warm-up, although its shot was never visited."""
    assert _phases(tmp_path, _piece(100, 129)) == COLD
    assert _phases(tmp_path, _piece(200, 229)) == COLD
    assert _phases(tmp_path, _piece(100, 129)) == WARM
    assert _phases(tmp_path, _piece(210, 215)) == WARM


def test_the_lead_in_needs_a_mark_too(tmp_path):
    """#802: a piece also renders its lead-in, which may lie in another shot."""
    assert _phases(tmp_path, _piece(100, 129)) == COLD
    assert _phases(tmp_path, _piece(110, 129, lead=20)) == COLD
    assert _phases(tmp_path, _piece(95, 129, lead=5)) == WARM


def test_the_pieces_before_it_add_up(tmp_path):
    """#802: a piece whose frames two others warmed needs no warm-up."""
    assert _phases(tmp_path, _piece(100, 129)) == COLD
    assert _phases(tmp_path, _piece(130, 159)) == COLD
    assert _phases(tmp_path, _piece(120, 140)) == WARM


def test_a_failed_warm_up_marks_nothing(tmp_path, monkeypatch):
    """#802: a warm-up that failed or was stopped proves nothing for its frames."""
    def fail(_outcome):
        raise JobFailure('The warm-up failed.')
    with monkeypatch.context() as patch:
        patch.setattr(render_check, 'check_warmup', fail)
        with pytest.raises(JobFailure):
            _flow(tmp_path, _piece(100, 129), prep_extra=MANY)[0].run()
    assert _phases(tmp_path, _piece(100, 129)) == COLD


def test_a_sound_render_marks_its_own_frames(tmp_path):
    """#802: a sound render's warm-up visits like a piece's; its frames 92 to 279 are marked and no others."""
    flow, _runner, _job = _audio_flow(tmp_path)
    flow.warm_up(replace(flow.prep(), camera_cut_starts=tuple(range(0, 400, 4)), playback_range=(0, 400)), 1)
    decide = [warmup.decide(flow.marker, p, flow.cvars_sha) is None
              for p in (audio_params(), _piece(92, 279), _piece(270, 280))]
    assert decide == [True, True, False]


def test_the_memory_check_plans_the_warm_up_the_job_makes(tmp_path):
    """#802: the RAM gate must not admit a piece as warm that then warms up."""
    first, other = _piece(100, 129), _piece(200, 229)
    for cuts, planned in ((MANY['camera_cut_starts'], [False, True]), ([0, 100, 200], [False, False])):
        flow, _runner, _job = _flow(tmp_path, first, prep_extra={'camera_cut_starts': cuts})
        flow.marker = warmup.marker_path(tmp_path, first.overlay_sha256, first.engine_build, 0)
        flow.warm_up(flow.prep(), 1)
        assert [reserve_local.warmup_planned(p, tmp_path, 0) for p in (first, other)] == planned


@pytest.mark.parametrize('kind', ['render', 'pilot'])
def test_the_warm_up_of_a_long_sequence_fits_the_time_limit(tmp_path, kind):
    """#806: 40 minutes at 24 frames a second with 500 shots, for a one-frame job and a memory test."""
    cuts = list(range(0, 57600, 115))[:500]
    flow, _runner, job = _flow(tmp_path, _piece(100, 129),
                               prep_extra={'camera_cut_starts': cuts, 'playback_range': [0, 57600]})
    prep = replace(flow.prep(), pilot_frames=tuple(cuts[::2]))
    flow.params = params(kind=kind)
    flow._warm_plan = lambda prep: UeFlow._warm_plan(flow, prep)
    flow.warm_up(prep, 1)
    data = json.loads(job.warmup_params.read_text(encoding='utf-8'))
    visits = {*data['camera_cut_starts'], *data['frames'], *range(0, 57600, data['step_frames'])}
    assert len(visits) <= 512 and set(cuts) <= visits and not data['only_frames']
    assert not warmup.needs_warmup(flow.marker, flow.params.map, flow.params.sequence, flow.cvars_sha)

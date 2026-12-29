# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which later jobs skip their warm-up after a piece's (#802): it visited the shots of its own frames only."""
import pytest

from sethlans_worker_agent.unreal_executor import cvars, job_dir, render_check, reserve_local, warmup
from sethlans_worker_agent.unreal_executor.job_flow import UeFlow
from sethlans_worker_agent.unreal_executor.outcomes import JobFailure
from tests.unit.worker.unreal._executor_fakes import params
from tests.unit.worker.unreal.sequence._pieces import audio_params, piece_params
from tests.unit.worker.unreal.sequence.test_audio_flow import _flow as _audio_flow
from tests.unit.worker.unreal.sequence.test_range_flow import _flow


def _piece(start, end, lead=0):
    return piece_params(start=start, end=end, lead=lead, shots=[[1, start, end + 1]])


def _phases(tmp_path, p):
    """The phases of one job; every job of a test uses the marker of one slot."""
    flow, runner, job = _flow(tmp_path, p)
    flow.run()
    job_dir.clear_output(job.output)
    return [phase for phase, *_rest in runner.launches]


COLD, WARM = ['prep', 'warmup', 'render'], ['prep', 'render']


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
            _flow(tmp_path, _piece(100, 129))[0].run()
    assert _phases(tmp_path, _piece(100, 129)) == COLD


def test_a_sound_render_marks_its_own_frames(tmp_path):
    """#802: a sound render's warm-up visits like a piece's; its frames 92 to 279 are marked and no others."""
    flow, _runner, _job = _audio_flow(tmp_path)
    flow.warm_up(flow.prep(), 1)
    decide = [warmup.decide(flow.marker, p, flow.cvars_sha) is None
              for p in (audio_params(), _piece(92, 279), _piece(270, 280))]
    assert decide == [True, True, False]


def test_a_one_frame_job_marks_the_whole_sequence(tmp_path):
    """#802: its warm-up steps through the whole sequence, as a memory test's does."""
    p = params()
    flow, _runner, _job = _flow(tmp_path, _piece(100, 129))
    frames, counts_for = UeFlow._warm_plan(flow, None)
    assert frames is None
    warmup.record_success(flow.marker, p.map, p.sequence, flow.cvars_sha, counts_for)
    assert _phases(tmp_path, _piece(500, 529)) == WARM


def test_the_memory_check_plans_the_warm_up_the_job_makes(tmp_path):
    """#802: the RAM gate must not admit a piece as warm that then warms up."""
    first, other = _piece(100, 129), _piece(200, 229)
    marker = warmup.marker_path(tmp_path, first.overlay_sha256, first.engine_build, 0)
    warmup.record_success(marker, first.map, first.sequence, cvars.warmup_cvars_sha256(first.merged), (100, 129))
    assert [reserve_local.warmup_planned(p, tmp_path, 0) for p in (first, other)] == [False, True]

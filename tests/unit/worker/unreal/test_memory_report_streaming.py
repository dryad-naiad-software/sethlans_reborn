# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A render's memory report says whether a second memory test with texture streaming on could help (#787). A memory
test says it in its result; a render that needs more than its test found needs it too, on every system.
"""
import pytest

from sethlans_worker_agent.unreal_executor import memory_report
from tests.unit.worker.unreal._memory_report_fakes import job_run, render_run, watch


def _possible(runs, streaming=True):
    return memory_report.body(job_run(runs, streaming=streaming))['streaming_possible']


@pytest.mark.parametrize('answer', [True, False])
def test_the_answer_of_the_prep(tmp_path, answer):
    """#787: no for a preset or project that cannot stream and for a job that streams already."""
    assert _possible([render_run(tmp_path, max_job=9000)], answer) is answer


def test_a_peak_from_loading_is_none_that_streaming_lowers(tmp_path):
    """#787: the rule of the memory test: streaming changes the render, not the warm-up."""
    warmup = render_run(tmp_path, 2, max_job=12000, phase='warmup')
    render = render_run(tmp_path, 1, max_job=9000, spill_watch=watch(spilled=False, shared=10))
    assert _possible([warmup, render]) is False
    assert _possible([warmup]) is False


def test_a_spill_is_always_the_render_s(tmp_path):
    """#787: only render launches are watched for it, whatever the warm-up needed."""
    warmup = render_run(tmp_path, 2, max_job=12000, phase='warmup')
    render = render_run(tmp_path, 1, max_job=9000, spill_watch=watch(spilled=True, cause='self', shared=2000))
    assert _possible([warmup, render]) is True


def test_no_figure_at_all_is_a_no(tmp_path):
    assert _possible([render_run(tmp_path)]) is False


def test_an_answer_that_is_not_known_is_left_out(tmp_path):
    """#787: the manager then asks for no second test and refuses nothing."""
    body = memory_report.body(job_run([render_run(tmp_path, max_job=9000)], streaming=None))
    assert 'streaming_possible' not in body and body['job_peak_mb'] == 9000


def test_another_program_does_not_hide_the_render_s_own_peak(tmp_path):
    """#787: the job's own peak can be over the line in a render that another program squeezed."""
    squeezed = watch(spilled=True, cause='contention', shared=2000)
    assert _possible([render_run(tmp_path, max_job=9000, spill_watch=squeezed)]) is True

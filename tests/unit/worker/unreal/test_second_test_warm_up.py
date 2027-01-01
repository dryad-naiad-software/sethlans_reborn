# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The warm-up of a second memory test, the one with texture streaming on (#828).

Where the first test (or any job) has warmed up everything, it visits its own frames only and marks nothing. In
every other case it is the full warm-up, which marks as before. ``PREP`` is a sequence of 1,928 frames with shots
from 0 and 99; the pilot's frames are 0 and 99.
"""
import json
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.unreal_executor import warm_ranges, warmup, warmup_second_test
from sethlans_worker_agent.unreal_executor.outcomes import JobFailure
from tests.unit.worker.unreal._executor_fakes import outcome
from tests.unit.worker.unreal.test_warmup_peak import ue_flow

NOW = 1_800_000_000.0
DAY = 24 * 3600


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    at = [NOW]
    monkeypatch.setattr(warmup, 'now', lambda: at[0])
    return at


def _flow(tmp_path, kind='pilot', forced=True):
    flow, runner = ue_flow(tmp_path, kind=kind)
    flow.force_streaming = forced
    return flow, runner


def _mark(flow, *frames, sequence=None, cvars='same', path=None):
    warmup.record_success(path or flow.marker, flow.params.map, sequence or flow.params.sequence,
                          flow.cvars_sha if cvars == 'same' else cvars, *frames)


def _visits(flow):
    """What the warm-up's parameters file asks for: ``(only these frames, frames, shot starts, stride)``."""
    data = json.loads(flow.job.warmup_params.read_text(encoding='utf-8'))
    return data['only_frames'], data['frames'], data['camera_cut_starts'], data['step_frames']


SHORT = (True, [0, 99], [], 1)
FULL = (False, [0, 99], [0, *range(99, 1928, 240)], 1928)  # the second shot is a long one (#912)


def _said(flow):
    return flow.summary.get('warmup'), flow.summary.get('warmup_second_test')


def test_after_the_first_test_it_visits_its_own_frames_only(tmp_path, clock):
    """#828: the first test's warm-up marks the sequence; the second one leaves that mark exactly as it is."""
    first, _runner = _flow(tmp_path, forced=False)
    first._warm_if_needed(first.prep())
    assert _visits(first) == FULL and _said(first) == ('ran', '')
    before = first.marker.read_bytes()
    clock[0] = NOW + DAY
    second, runner = _flow(tmp_path)
    assert second._warm_if_needed(second.prep()) is True
    assert _visits(second) == SHORT and _said(second) == ('ran(short)', warmup_second_test.SHORT)
    assert second.marker.read_bytes() == before
    phase, attempt, kwargs = runner.launches[-1]
    assert (phase, attempt, kwargs['sample']) == ('warmup', 1, True)  # its memory is measured as before


def test_the_time_limit_and_the_end_are_the_usual_ones(tmp_path):
    """#828: a cold driver cache can still make the short one long; the limit only stops a warm-up that hangs."""
    flow, _runner = _flow(tmp_path)
    _mark(flow)
    flow.warm_up(flow.prep(), 1)
    data = json.loads(flow.job.warmup_params.read_text(encoding='utf-8'))
    assert (data['time_limit_s'], data['hold_seconds'], data['step_seconds']) == (3600, 1, 1)


NOT_ENOUGH = {
    'no mark': lambda flow, clock: None,
    'ten days': lambda flow, clock: (_mark(flow), clock.__setitem__(0, NOW + 10 * DAY + 1)),
    'some frames': lambda flow, clock: _mark(flow, (0, 1927)),
    'other sequence': lambda flow, clock: _mark(flow, sequence='/Game/Other'),
    'other console variables': lambda flow, clock: _mark(flow, cvars='other'),
    'another place': lambda flow, clock: _mark(flow, path=flow.marker.with_name('marker-s1.json')),
}


@pytest.mark.parametrize('mark', NOT_ENOUGH.values(), ids=NOT_ENOUGH)
def test_without_a_mark_that_covers_everything_it_is_the_full_one(tmp_path, clock, mark):
    """#828: and the full one marks the whole sequence, as every full warm-up does."""
    flow, _runner = _flow(tmp_path)
    mark(flow, clock)
    flow._warm_if_needed(flow.prep())
    assert _visits(flow) == FULL and _said(flow) == ('ran', warmup_second_test.NO_MARK)
    assert not warmup.needs_warmup(flow.marker, flow.params.map, flow.params.sequence, flow.cvars_sha)


@pytest.mark.parametrize('kind,forced', [('pilot', False), ('render', True)], ids=['first-test', 'render'])
def test_every_other_job_is_unchanged(tmp_path, kind, forced):
    """#828: with the same mark; a job whose card's result has streaming on is no memory test."""
    flow, _runner = _flow(tmp_path, kind, forced)
    _mark(flow)
    flow.warm_up(flow.prep(), 1)
    only, _frames, cuts, step = _visits(flow)
    assert (only, cuts, step) == (FULL[0], *FULL[2:]) and _said(flow) == ('ran', '')


@pytest.mark.parametrize('removed', [True, False], ids=['mark-removed', 'mark-kept'])
def test_the_warm_up_before_a_second_render_is_full(tmp_path, monkeypatch, removed):
    """#828: the first render showed that something was not prepared, so the mark was wrong."""
    flow, runner = _flow(tmp_path)
    _mark(flow)
    if not removed:  # a mark that could not be written is only logged
        monkeypatch.setattr(warmup, 'remove_pair', lambda *args: None)
    prep = flow.prep()
    flow._warm_if_needed(prep)
    assert _visits(flow) == SHORT
    monkeypatch.setattr(flow, 'render', lambda prep, attempt: (None, SimpleNamespace(retry=attempt == 1), None))
    flow._render_with_retry(prep)
    assert _visits(flow) == FULL and _said(flow) == ('ran(retry)', warmup_second_test.RETRY)
    assert [launch[:2] for launch in runner.launches] == [('prep', 1), ('warmup', 1), ('warmup', 2)]


def test_a_short_one_that_fails_leaves_the_mark(tmp_path, monkeypatch):
    """#828: and the summary still says which one it was."""
    flow, runner = _flow(tmp_path)
    _mark(flow)
    before, prep, launch = flow.marker.read_bytes(), flow.prep(), runner.launch

    def times_out(*args, **kwargs):
        run = launch(*args, **kwargs)
        run.outcome = outcome(reason='timeout', exit_code=None, marker=False)
        return run
    monkeypatch.setattr(runner, 'launch', times_out)
    with pytest.raises(JobFailure):
        flow.warm_up(prep, 1)
    assert flow.marker.read_bytes() == before and _said(flow) == ('', warmup_second_test.SHORT)


def test_a_sequence_with_more_shots_than_fit_needs_the_same_shots_only(tmp_path):
    """#828, #806: its full warm-up never marks the whole sequence, and a second one would visit the same shots."""
    full = warm_ranges.steps([0], range(0, 60000, 10), (0, 60000), 24)
    assert len(full.counts_for) > 1 and warm_ranges.WHOLE not in full.counts_for
    flow, _runner = _flow(tmp_path)
    prep = flow.prep()
    _mark(flow, *full.counts_for[:-1])
    assert warmup_second_test.plan(flow, prep, full, 1) is full
    _mark(flow, full.counts_for[-1])
    assert warmup_second_test.plan(flow, prep, full, 1) == warm_ranges.Plan((), [0, 99])

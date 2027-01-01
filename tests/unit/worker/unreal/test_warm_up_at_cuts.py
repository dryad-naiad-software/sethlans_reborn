# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The warm-up of a memory test or one-frame job in a sequence with camera cuts (#912): every shot start and the job's own
frames, and inside a long shot one more visit every 240 frames. It also visited every 24th frame, 4 seconds each, which
was half of a memory test.
"""
import pytest

from sethlans_worker_agent.unreal_executor import warm_ranges, warmup, warmup_second_test
from tests.unit.worker.unreal.test_warmup_frame_limit import ALL_SHADERS, Editor
from tests.unit.worker.unreal.test_warmup_peak import ue_flow

# a real edit: 1,558 frames, 32 shots, the longest of 147
CUTS = [0, 141, 280, 427, 494, 628, 654, 729, 809, 839, 894, 920, 989, 1013, 1056, 1071, 1091, 1107, 1139, 1154, 1181, 1201,
        1250, 1269, 1311, 1354, 1412, 1462, 1489, 1513, 1528, 1549]
END, OWN = 1558, [989, 1013]
WHOLE = (warm_ranges.WHOLE,)


def visits(plan, own, playback):
    """What the script visits (``visit_list``): the stride from the first frame, the shot starts, the own frames."""
    return sorted({*range(*playback, plan.step), *(f for f in (*plan.cuts, *own) if playback[0] <= f < playback[1])})


def steps(own, cuts, end, step=24):
    plan = warm_ranges.steps(own, cuts, (0, end), step)
    return plan, visits(plan, own, (0, end))


@pytest.mark.parametrize('own, more', [(OWN, []), ([1030], [1030])], ids=['memory test', 'one frame inside a shot'])
def test_with_cuts_it_visits_them_and_the_own_frames_only(own, more):
    plan, visited = steps(own, CUTS, END)
    assert visited == sorted([*CUTS, *more]) and plan.counts_for == WHOLE
    assert plan.said == f'{len(visited)} (cuts)'


@pytest.mark.parametrize('cuts', [[], [0], [-5, 0, 1558, 2000]], ids=['none', 'first frame only', 'outside the sequence'])
def test_without_a_known_cut_it_steps_through_the_sequence(cuts):
    plan, visited = steps([5], cuts, END)
    assert visited == sorted([5, *range(0, END, 24)]) and plan.counts_for == WHOLE
    assert plan.said == f'{len(visited)} (every 24 frames)'


def test_a_sequence_that_does_not_start_at_zero():
    plan = warm_ranges.steps([-50], [-100, -40, 300], (-100, 320), 24)
    assert visits(plan, [-50], (-100, 320)) == [-100, -50, -40, 200, 300]


def test_a_long_shot_gets_a_visit_every_240_frames():
    _plan, visited = steps([0], [0, 50, 1050, 1100], 1150)
    assert visited == [0, 50, 290, 530, 770, 1010, 1050, 1100]


@pytest.mark.parametrize('length, inside', [(240, []), (241, [340]), (480, [340]), (481, [340, 580])])
def test_the_length_from_which_a_shot_is_long(length, inside):
    """The last shot is as long as the end of the sequence says."""
    for cuts, end in (([0, 100, 100 + length], 200 + length), ([0, 100], 100 + length)):
        _plan, visited = steps([0], cuts, end)
        assert visited == sorted([*cuts, *inside])


@pytest.mark.parametrize('shots, length', [(100, 2000), (511, 241), (512, 241), (2, 200000)],
                         ids=['thinned', 'room for one', 'room for none', 'two very long shots'])
def test_visits_inside_long_shots_give_way_to_shot_starts(shots, length):
    starts = list(range(0, shots * length, length))
    plan, visited = steps([0], starts, shots * length)
    assert len(visited) == warm_ranges.MAX_STEPS and set(starts) <= set(visited) and plan.counts_for == WHOLE
    assert plan.said == '512 (cuts)'
    if shots == 100:  # spread over the whole sequence, not its beginning only
        gaps = [after - before for before, after in zip(visited, visited[1:])]
        assert max(gaps) <= 3 * warm_ranges.LONG_SHOT_FRAMES


def _flow(tmp_path, forced=False):
    flow, runner = ue_flow(tmp_path, kind='pilot')
    flow.force_streaming = forced
    runner.prep.update(pilot_frames=OWN, camera_cut_starts=CUTS, playback_range=[0, END])
    return flow


def test_the_script_visits_the_cuts_and_has_all_shaders_compiled_at_each(monkeypatch, tmp_path):
    """The worker's own parameters file, read by the real script."""
    flow = _flow(tmp_path)
    flow.warm_up(flow.prep(), 1)
    editor = Editor(monkeypatch, tmp_path)
    monkeypatch.setenv('SETHLANS_UE_JOB_PARAMS', str(flow.job.warmup_params))
    editor.end, editor.result = END, flow.job.warmup_result
    assert editor.start().finish(frames=5000)['ok'] is True
    assert [frame for frame, _at, _calls in editor.shown] == CUTS
    assert editor.did.count(ALL_SHADERS) == len(CUTS)
    assert flow.summary.get('warmup_visits') == '32 (cuts)'


def test_the_second_memory_test_after_it_is_still_short(tmp_path):
    """#828: the first test's mark covers the whole sequence."""
    first = _flow(tmp_path)
    first._warm_if_needed(first.prep())
    assert not warmup.needs_warmup(first.marker, first.params.map, first.params.sequence, first.cvars_sha)
    second = _flow(tmp_path, forced=True)
    second._warm_if_needed(second.prep())
    assert second.summary.get('warmup_second_test') == warmup_second_test.SHORT
    assert second.summary.get('warmup_visits') == '2'

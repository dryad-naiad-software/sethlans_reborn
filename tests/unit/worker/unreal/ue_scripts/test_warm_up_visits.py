# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The warm-up script's visit list (``ue_scripts/sethlans_warm_up.py``; Unreal foundation FR-UE-9, sequence rendering
FR-SW-6). A by-hand run found a 3-frame piece's warm-up stepping the whole sequence (101 visits, 11 minutes): the
stride and every camera-cut start were always visited. A piece (``only_frames``) now visits its own frames only.
The function is taken from the script's source: the script runs ``main()`` (an editor session) when loaded.
"""
import ast

import pytest

from sethlans_worker_agent.unreal_executor import job_dir, warm_ranges

SCRIPT = job_dir.SCRIPTS_SOURCE / job_dir.WARMUP_SCRIPT


def _visit_list(params):
    tree = ast.parse(SCRIPT.read_text(encoding='utf-8'))
    func, = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'visit_list']
    namespace = {'P': params}
    exec(compile(ast.Module(body=[func], type_ignores=[]), str(SCRIPT), 'exec'), namespace)  # noqa: S102 - our file
    return namespace['visit_list']


CUTS = [0, 99, 202, 309, 965, 1810]


def test_a_piece_visits_only_its_own_frames():
    visit = _visit_list({'only_frames': True, 'frames': [150, 99, 150, 5000], 'camera_cut_starts': CUTS,
                         'step_frames': 24})
    assert visit(0, 1928) == [99, 150]


def test_a_piece_visits_as_many_frames_as_the_worker_plans():
    """#802: the script's limit is the worker's; a lower one would leave shots cold that are then marked."""
    visit = _visit_list({'only_frames': True, 'frames': list(range(300)), 'step_frames': 24})
    assert visit(0, 1928) == list(range(warm_ranges.MAX_VISITS))


@pytest.mark.parametrize('length,cuts,own', [
    (1928, CUTS, [1000]), (57600, [], [0]), (57600, range(0, 57600, 115), range(0, 57600, 230)),
    (57600, range(0, 57600, 60), range(5, 57600, 230)), (512 * 24, [], [0]), (512 * 24 + 1, [], [0]),
    (600, range(0, 512), [5]), (600, range(0, 513), [599]),
], ids=['short', 'long', '501 shots', '960 shots', 'just fits', 'just does not', 'full of cuts', 'one cut too many'])
def test_a_long_sequence_stays_within_the_time_limit(length, cuts, own):
    """#806: every 24th frame of a 40-minute sequence took 2,400 visits of 4 s, against a limit of 3600 s."""
    own = list(own)[:256]
    plan = warm_ranges.steps(own, list(cuts), (0, length), 24)
    visits = _visit_list({'frames': own, 'camera_cut_starts': list(plan.cuts), 'step_frames': plan.step})(0, length)
    assert len(visits) <= warm_ranges.MAX_STEPS and 0 in visits and set(own) <= set(visits)
    everything = {*cuts, *own, 0}
    assert (plan.counts_for == (warm_ranges.WHOLE,)) == (everything <= set(visits)) == (len(everything) <= 512)
    today = _visit_list({'frames': own, 'camera_cut_starts': list(cuts), 'step_frames': 24})(0, length)
    if len(today) <= warm_ranges.MAX_STEPS:
        assert visits == today


def test_other_jobs_keep_the_stride_and_every_cut():
    visit = _visit_list({'frames': [1000], 'camera_cut_starts': CUTS, 'step_frames': 24})
    visits = visit(0, 1928)
    assert len(visits) > 80 and {1000, 965, 1810} <= set(visits)
    assert _visit_list({'only_frames': False, 'frames': [1000], 'step_frames': 24})(0, 1928) == \
        _visit_list({'frames': [1000], 'step_frames': 24})(0, 1928)

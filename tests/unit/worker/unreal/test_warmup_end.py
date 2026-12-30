# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The end of a warm-up (#814, #818): the script asks Unreal to finish what it prepares, draws, and asks again until
nothing new came up. The script is run whole against the small ``unreal`` of the frame limit tests; its clock moves
on by what each finish takes.
"""
import json
import sys

import pytest

from sethlans_worker_agent.unreal_executor import render_check
from sethlans_worker_agent.unreal_executor.outcomes import JobFailure
from sethlans_worker_agent.unreal_executor.runner_types import WARMUP_SUCCESS
from tests.unit.worker.unreal._executor_fakes import outcome
from tests.unit.worker.unreal._process_runner_world import World
from tests.unit.worker.unreal.test_warmup_frame_limit import FINISH, FRAME_S, PARAMS, Editor, warm
from tests.unit.worker.unreal.test_warmup_peak import ue_flow

HOLD = PARAMS['hold_seconds']


def run(monkeypatch, tmp_path, finishing, **extra):
    """The editor after a whole warm-up, its result, and when each finish began and ended."""
    editor = Editor(monkeypatch, tmp_path, **extra)
    editor.finishing, times, console = list(finishing), [], editor.console

    def timed(context, text):
        began = editor.now
        console(context, text)
        if text == FINISH:
            times.append((began, editor.now))
    editor.console = timed
    monkeypatch.setitem(sys.modules, 'unreal', editor.module())
    return editor.start(), editor.finish(), times


@pytest.mark.parametrize('finishing, quiet', [
    ([0.0, 0.0], True), ([350.0, 0.9], True), ([350.0, 20.0, 5.0, 0.0], True),
    ([350.0, 5.0, 4.0, 3.0, 2.0, 0.5], True), ([350.0, 5.0, 4.0, 3.0, 2.0, 1.0], False),
], ids=['nothing to do', 'one long mesh', 'quiet in round 3', 'quiet in round 5', 'never quiet'])
def test_it_ends_with_the_first_finish_after_drawing_that_found_nothing_new(monkeypatch, tmp_path, finishing, quiet):
    """#814, #818: also a warm-up that never got quiet is a good one, and the last thing done is always a finish."""
    editor, result, times = run(monkeypatch, tmp_path, finishing)
    assert result['ok'] is True and result['quiet'] is quiet
    assert result['finishes'] == pytest.approx(finishing) and len(times) == len(finishing)
    assert editor.did[-2:] == [FINISH, 'quit'] and editor.logs[-1] == '[Warm] done, quitting'
    assert WARMUP_SUCCESS.search(editor.logs[-1])
    said = [text for text in editor.logs if 'finish ' in text]
    assert said == [f'[Warm] finish {n} {what}' for n, s in enumerate(finishing, 1)
                    for what in ('began', f'took {s:.1f} s')]


def test_the_drawing_is_timed_from_the_end_of_the_finish(monkeypatch, tmp_path):
    """#818: timed from before a finish of 350 s, nothing would be drawn after it."""
    _editor, _result, times = run(monkeypatch, tmp_path, [350.0, 20.0, 0.0])
    drawn = [began - ended for (_b, ended), (began, _e) in zip(times, times[1:])]
    assert drawn == pytest.approx([HOLD, HOLD], abs=2 * FRAME_S)


def test_the_last_visited_frame_is_drawn_before_the_first_finish(monkeypatch, tmp_path):
    """#818: a finish in the same tick as the visit would miss what the frame needs."""
    editor = Editor(monkeypatch, tmp_path).start()
    while '[Warm] stepped through' not in editor.logs:
        editor.now += FRAME_S
        editor.callback(FRAME_S)
    seen = editor.now
    while FINISH not in editor.did:
        editor.now += FRAME_S
        editor.callback(FRAME_S)
    assert editor.now - seen == pytest.approx(PARAMS['step_seconds'], abs=2 * FRAME_S)


def test_a_tick_that_comes_in_during_a_finish_does_nothing(monkeypatch, tmp_path):
    """#818: Unreal can draw its progress window from inside the command, and that calls the script again."""
    editor = Editor(monkeypatch, tmp_path)
    editor.finishing, asked = [350.0, 0.0], []

    editor.compiling = [60.0]

    def during():
        before = len(editor.did), len(editor.logs)
        editor.callback(FRAME_S)
        asked.append((len(editor.did), len(editor.logs)) == before)
    editor.during = during
    result = editor.start().finish()
    assert asked == [True] * 4 and result['ok'] is True and editor.did.count('quit') == 1


def test_the_time_of_a_finish_does_not_count_as_slow_drawing(monkeypatch, tmp_path):
    """#818: nothing is drawn while Unreal finishes."""
    editor = Editor(monkeypatch, tmp_path, max_fps=30)
    editor.finishing, editor.compiling = [350.0, 0.0], [60.0]
    result = editor.start().finish()
    assert result['frames_per_second'] == pytest.approx(1 / FRAME_S, abs=0.5)


def test_an_unreal_without_the_command_fails_by_name_before_the_map_is_loaded(monkeypatch, tmp_path):
    """#818: an unknown console command says nothing, which would read as "everything is ready"."""
    editor = Editor(monkeypatch, tmp_path)
    editor.asset_cvar = ''
    result = editor.start().finish()
    assert result['ok'] is False and 'Editor.AsyncAssetCompilation,' in result['error']
    assert 'load the map' not in editor.did and '[Warm] done, quitting' not in editor.logs


def test_a_variable_that_is_off_is_still_there(monkeypatch, tmp_path):
    """#818: 0 is a value, not a missing variable."""
    editor = Editor(monkeypatch, tmp_path)
    editor.asset_cvar = '0'
    assert editor.start().finish()['ok'] is True


def test_a_finish_that_raises_fails_the_warm_up_once(monkeypatch, tmp_path):
    """#818."""
    editor = Editor(monkeypatch, tmp_path)

    def broken():
        raise RuntimeError('no such call')
    editor.compile_all = lambda: None
    monkeypatch.setitem(sys.modules, 'unreal', editor.module())
    editor.during = broken
    result = editor.start().finish()
    editor.callback(FRAME_S)
    assert (result['ok'], result['error']) == (False, 'no such call')
    assert editor.did.count(FINISH) == editor.did.count('quit') == 1 and '[Warm] done, quitting' not in editor.logs


NEW_WORK = 'Unreal still found something new to prepare each time the warm-up asked it to finish (seconds: {}). ' \
           'The render may have to prepare more itself.'
LEFT_OUT = 'The warm-up had no time to compile all shaders at {} of its frames; the render may compile some itself. ' \
           'A higher warmup_timeout_seconds gives it more time.'


@pytest.mark.parametrize('results, warnings', [
    ([{'quiet': True, 'finishes': [350.0, 0.0]}], ()),
    ([{'quiet': False, 'finishes': [350.0, 5, 4.0, 3.0, 2.0, 1.0]}], (NEW_WORK.format('5.0, 4.0, 3.0, 2.0, 1.0'),)),
    ([{'quiet': False, 'finishes': ['5\nmade up']}], (NEW_WORK.format('unknown'),)),
    ([{'quiet': False, 'finishes': [1, 'made up']}], (NEW_WORK.format('unknown'),)),
    ([{'quiet': False, 'finishes': [1, 2.0]}, None], (NEW_WORK.format('2.0'),)),
    (['[' * 200000], ()), ([None], ()),
    ([{'quiet': True, 'shaders_left_out': 3}], (LEFT_OUT.format(3),)),
    ([{'quiet': False, 'finishes': [1, 2.0], 'shaders_left_out': 1}], (LEFT_OUT.format(1), NEW_WORK.format('2.0'))),
    ([{'quiet': True, 'shaders_left_out': '3\nmade up'}], ()), ([{'quiet': True, 'shaders_left_out': True}], ()),
], ids=['quiet', 'never quiet', 'only the first', 'made up', 'a second warm-up without a result', 'broken', 'none',
        'no time for shaders', 'both', 'made up shaders', 'no number'])
def test_what_a_warm_up_could_not_do_is_named_and_it_counts(monkeypatch, tmp_path, results, warnings):
    """#818, #820: without a mark every job of the sequence would warm up again."""
    _params, summary = warm(monkeypatch, tmp_path, None, results)
    assert summary.warnings() == warnings and (tmp_path / 'marker.json').is_file()


WAITING = 'Waiting for static meshes to be ready 332/333 (/Game/Tree) ...'


@pytest.mark.parametrize('lines, step', [
    (['[Warm] frame 24', '[Warm] finish 1 began', f'[1][2]LogStaticMesh: Display: {WAITING}'],
     ' The last step in its log: Waiting for static meshes to be ready 332/333 (/Game/Tree).'),
    ([WAITING, 'LogPython: [Warm] finish 2 began', 'LogTemp: something else'],
     ' The last step in its log: [Warm] finish 2 began.'),
    (['LogTemp: something else'], ''),
], ids=['a mesh', 'no line of Unreal', 'nothing known'])
def test_an_endless_wait_is_ended_by_the_worker_and_says_what_it_waited_for(tmp_path, lines, step):
    """#818: the script has no time limit, so the worker's is the only thing that ends such a warm-up."""
    world = World(tmp_path)
    world.steps[2] = lambda: world.log(*lines)
    world.scenario = lambda tick, first=world.scenario: (first(tick), setattr(world.root, 'cpu', tick * 50.0))
    ended = world.run(world.spec(success_marker=WARMUP_SUCCESS, timeout_s=300, hang_s=120))
    assert ended.reason == 'timeout' and not world.root.alive
    with pytest.raises(JobFailure) as failure:
        render_check.check_warmup(ended)
    assert str(failure.value) == (f'Unreal warm-up timed out after {int(ended.wall_s)} s.{step} '
                                  'The worker setting warmup_timeout_seconds sets this limit.')


def test_a_warm_up_that_ran_out_of_time_leaves_no_mark(tmp_path):
    """#818: a mark would tell the next jobs for ten days that everything is ready."""
    flow, runner = ue_flow(tmp_path)
    prep, launch = flow.prep(), runner.launch

    def late(*args, **kwargs):
        run = launch(*args, **kwargs)
        run.outcome = outcome(reason='timeout', exit_code=None, marker=False)
        return run
    runner.launch = late
    with pytest.raises(JobFailure, match='warmup_timeout_seconds'):
        flow.warm_up(prep, 1)
    assert not (tmp_path / 'marker.json').exists()
    flow.job.warmup_result.write_text(json.dumps({'quiet': False}), encoding='utf-8')
    with pytest.raises(JobFailure):
        flow.warm_up(prep, 2)
    assert not flow.job.warmup_result.exists()  # nothing of an earlier warm-up speaks for a later one

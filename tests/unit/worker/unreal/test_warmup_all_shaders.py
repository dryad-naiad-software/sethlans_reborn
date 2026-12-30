# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A warm-up has Unreal compile all shaders of what is loaded at every shot start (#820): the editor compiles only those
it draws, and the render then compiled the rest itself. The script is run whole against the small ``unreal`` of the
frame limit tests: a sequence of 48 frames, a visit every 24.
"""
import sys

import pytest

from sethlans_worker_agent import config_unreal
from sethlans_worker_agent.unreal_executor import executor
from tests.unit.worker.unreal.test_warmup_frame_limit import ALL_SHADERS, FINISH, FRAME_S, PARAMS, Editor


@pytest.mark.parametrize('params, visited, compiled', [
    ({'camera_cut_starts': [0, 30]}, [0, 24, 30], [0, 30]),
    ({'camera_cut_starts': [0], 'frames': [0]}, [0, 24], [0, 24]),
    ({'camera_cut_starts': [], 'frames': [30]}, [0, 24, 30], [30]),
    ({'camera_cut_starts': [30], 'frames': [10]}, [0, 10, 24, 30], [10, 30]),
    ({'only_frames': True, 'frames': [5, 7], 'camera_cut_starts': [0]}, [5, 7], [5, 7]),
], ids=['shot starts, not the stride', 'the last visited frame', 'no shots', "the job's own frame", "a piece's own frames"])
def test_all_shaders_are_compiled_before_a_shot_start_is_left(monkeypatch, tmp_path, params, visited, compiled):
    """#820: per shot, because an object that is spawned for a shot exists only while it is shown."""
    editor = Editor(monkeypatch, tmp_path, **params).start()
    assert editor.finish()['ok'] is True
    assert [frame for frame, _at, _calls in editor.shown] == visited
    assert [text for text in editor.logs if text.endswith(' began')][:len(compiled)] == \
        [f'[Warm] all shaders of frame {frame} began' for frame in compiled]
    done = [sum(1 for c in compiled if c < frame) for frame in visited]
    assert [calls for _frame, _at, calls in editor.shown] == done
    assert editor.did[-4:] == [ALL_SHADERS, FINISH, FINISH, 'quit']


def test_a_long_compile_leaves_every_frame_its_full_time(monkeypatch, tmp_path):
    """#820: timed from before the call, the next frame would be left again at once. And the frame that was compiled
    was drawn first, so that what it shows is loaded."""
    editor = Editor(monkeypatch, tmp_path, camera_cut_starts=[0, 24, 30])
    editor.compiling = [300.0, 7.0, 0.0]
    editor.start().finish()
    times = [at for _frame, at, _calls in editor.shown]
    step = PARAMS['step_seconds']
    assert [after - before for before, after in zip(times, times[1:])] == \
        pytest.approx([step + 300.0, step + 7.0], abs=2 * FRAME_S)
    assert '[Warm] all shaders of frame 0 took 300.0 s' in editor.logs


def long_warm_up(monkeypatch, tmp_path, shots, compiling):
    """A warm-up of ``shots`` shots of one frame at the default times; the editor, its result and how long it took."""
    editor = Editor(monkeypatch, tmp_path, camera_cut_starts=list(range(shots)), step_frames=shots, step_seconds=4,
                    hold_seconds=60)
    editor.end, editor.compiling, began = shots, list(compiling), editor.now
    return editor.start(), editor.finish(frame_s=4.01, frames=2 * shots + 100), editor.now - began


def test_a_long_sequence_leaves_out_calls_and_not_frames(monkeypatch, tmp_path):
    """#820: 512 shots with calls of 1.7 s would leave too little of the hour for the start and a long mesh."""
    editor, result, took = long_warm_up(monkeypatch, tmp_path, 512, [1.7] * 512)
    calls = editor.did.count(ALL_SHADERS)
    assert len(editor.shown) == 512 and 0 < calls < 512 and result['shaders_left_out'] == 512 - calls
    assert result['ok'] is True and took < 0.8 * PARAMS['time_limit_s']
    assert [text for text in editor.logs if 'no time left' in text] == \
        [f'[Warm] no time left to compile all shaders from frame {calls} on']


def test_a_first_call_that_uses_up_the_time_is_the_only_one(monkeypatch, tmp_path):
    """#820."""
    editor, result, _took = long_warm_up(monkeypatch, tmp_path, 10, [2700.0])
    assert editor.did.count(ALL_SHADERS) == 1 and result['shaders_left_out'] == 9 and len(editor.shown) == 10
    assert result['ok'] is True and editor.logs[-1] == '[Warm] done, quitting'


def test_a_short_sequence_leaves_nothing_out(monkeypatch, tmp_path):
    """#820."""
    editor, result, _took = long_warm_up(monkeypatch, tmp_path, 10, [300.0] + [20.0] * 9)
    assert editor.did.count(ALL_SHADERS) == 10 and result['shaders_left_out'] == 0
    assert not [text for text in editor.logs if 'no time left' in text]


def test_the_script_is_told_the_limit_the_worker_ends_it_at(monkeypatch):
    """#820."""
    monkeypatch.setattr(config_unreal, 'WARMUP_TIMEOUT_SECONDS', 1234)
    assert executor._flow_config('profile').warmup_limit_s == 1234


def test_an_unreal_without_the_function_fails_by_name_before_the_map_is_loaded(monkeypatch, tmp_path):
    """#820, #283: never a warm-up that silently leaves it out."""
    editor = Editor(monkeypatch, tmp_path)
    del sys.modules['unreal'].AutomationLibrary.finish_loading_before_screenshot
    result = editor.start().finish()
    assert result['ok'] is False and 'finish_loading_before_screenshot' in result['error']
    assert 'load the map' not in editor.did


def test_a_call_that_raises_fails_the_warm_up_once(monkeypatch, tmp_path):
    """#820."""
    editor = Editor(monkeypatch, tmp_path)

    def broken():
        raise RuntimeError('no such call')
    editor.during = broken
    result = editor.start().finish()
    editor.callback(FRAME_S)
    assert (result['ok'], result['error']) == (False, 'no such call')
    assert editor.did.count(ALL_SHADERS) == editor.did.count('quit') == 1 and FINISH not in editor.did

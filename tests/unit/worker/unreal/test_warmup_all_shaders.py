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

from tests.unit.worker.unreal.test_warmup_frame_limit import ALL_SHADERS, FINISH, FRAME_S, PARAMS, Editor


@pytest.mark.parametrize('params, visited, compiled', [
    ({'camera_cut_starts': [0, 30]}, [0, 24, 30], [0, 30]),
    ({'camera_cut_starts': [0]}, [0, 24], [0, 24]),
    ({'camera_cut_starts': []}, [0, 24], [24]),
    ({'only_frames': True, 'frames': [5, 7], 'camera_cut_starts': [0]}, [5, 7], [5, 7]),
], ids=['shot starts, not the stride', 'the last visited frame', 'no shots', "a piece's own frames"])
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

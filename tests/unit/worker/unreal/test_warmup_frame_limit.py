# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The warm-up's frame rate limit (#786): on Linux the warm-up script limits Unreal to 30 frames per second before the
map is loaded, and the job's summary says what Unreal itself had at the end. On Windows nothing of it is in the
parameters, in what the script logs and does, in its result or in the summary.

The script is run whole against a small ``unreal`` of the verified names it uses, with a clock of its own.
"""
import json
import re
import sys
import types
from dataclasses import replace

import pytest

from sethlans_worker_agent.unreal_executor import job_dir, system_table, warmup_frame_limit
from tests._unreal_system import LINUX, WINDOWS, pin_system
from tests.unit.worker.unreal.test_warmup_peak import ue_flow

SCRIPT = job_dir.SCRIPTS_SOURCE / job_dir.WARMUP_SCRIPT
PARAMS = {'map': '/Game/Map', 'sequence': '/Game/Seq', 'frames': [0], 'step_frames': 24, 'step_seconds': 1,
          'hold_seconds': 2, 'time_limit_s': 3600, 'scalability': 4}
FRAME_S = 0.05
ALL_SHADERS = 'all shaders'
FINISH = 'Editor.AsyncAssetCompilationFinishAll'


class Editor:
    """Unreal as far as the warm-up script asks it; ``tick`` draws one frame."""

    def __init__(self, monkeypatch, tmp_path, **extra):
        self.now, self.did, self.logs, self.cvar, self.callback = 1000.0, [], [], '0', None
        self.finishing, self.during, self.asset_cvar = [], None, '1'  # what each finish takes; what happens in it
        self.end = 48        # the sequence's frames
        self.shown = []      # (frame, when, the calls for all shaders before it)
        self.compiling = []  # what each call for all shaders takes
        self.result = tmp_path / 'result.json'
        params = tmp_path / 'params.json'
        params.write_text(json.dumps({**PARAMS, 'result_path': str(self.result), **extra}), encoding='utf-8')
        monkeypatch.setenv('SETHLANS_UE_JOB_PARAMS', str(params))
        monkeypatch.setitem(sys.modules, 'unreal', self.module())
        monkeypatch.setitem(sys.modules, 'time', types.SimpleNamespace(time=lambda: self.now))

    def console(self, _context, text):
        self.did.append(text)
        if text.startswith('t.MaxFPS '):
            self.cvar = text.split()[1]
        if text == FINISH:
            self.now += self.finishing.pop(0) if self.finishing else 0.0
            if self.during is not None:
                self.during()

    def compile_all(self):
        """``AutomationLibrary.finish_loading_before_screenshot``: takes no argument and returns nothing."""
        self.did.append(ALL_SHADERS)
        self.now += self.compiling.pop(0) if self.compiling else 0.0
        if self.during is not None:
            self.during()

    def register(self, callback):
        self.callback = callback
        return 'handle'

    def module(self):
        space = types.SimpleNamespace
        registry = space(wait_for_completion=lambda: None, get_assets_by_class=lambda path, recursive: [])
        sequence = space(get_playback_start=lambda: 0, get_playback_end=lambda: self.end)
        return space(
            log=self.logs.append, log_error=self.logs.append, log_warning=self.logs.append,
            SystemLibrary=space(execute_console_command=self.console, quit_editor=lambda: self.did.append('quit'),
                                get_console_variable_string_value=lambda name: {
                                    't.MaxFPS': self.cvar, 'Editor.AsyncAssetCompilation': self.asset_cvar}[name]),
            AssetRegistryHelpers=space(get_asset_registry=lambda: registry), TopLevelAssetPath=lambda *names: names,
            LevelEditorSubsystem='levels', load_asset=lambda path: sequence,
            get_editor_subsystem=lambda name: space(load_level=lambda path: self.did.append('load the map')),
            LevelSequenceEditorBlueprintLibrary=space(open_level_sequence=lambda asset: None,
                                                      set_global_position=self.show),
            AutomationLibrary=space(finish_loading_before_screenshot=self.compile_all),
            MovieSceneSequencePlaybackParams=space, FrameTime=lambda frame: frame, FrameNumber=lambda frame: frame,
            MovieScenePositionType=space(FRAME=0), UpdatePositionMethod=space(SCRUB=0),
            MovieSceneTimeUnit=space(DISPLAY_RATE=0), register_slate_post_tick_callback=self.register,
            unregister_slate_post_tick_callback=lambda handle: None)

    def show(self, params, _unit):
        self.shown.append((params.frame, self.now, self.did.count(ALL_SHADERS)))

    def start(self):
        exec(compile(SCRIPT.read_text(encoding='utf-8'), str(SCRIPT), 'exec'), {'__name__': 'warm'})  # noqa: S102
        return self

    def finish(self, frame_s=FRAME_S, frames=400):
        for _ in range(frames):
            if 'quit' in self.did:
                return json.loads(self.result.read_text(encoding='utf-8'))
            self.now += frame_s
            self.callback(frame_s)
        raise AssertionError('the warm-up never ended')


def test_the_limit_is_set_before_the_map_is_loaded_and_read_back_at_the_end(monkeypatch, tmp_path):
    """#786: the exact lines are what a repeat test on real hardware reads."""
    editor = Editor(monkeypatch, tmp_path, max_fps=30).start()
    result = editor.finish()
    assert editor.did[0] == 't.MaxFPS 30' and 'load the map' in editor.did
    assert editor.logs[0] == '[Warm] frame limit at the start: t.MaxFPS 30'
    rate = result['frames_per_second']
    assert editor.logs[-2:] == [f'[Warm] frame limit at the end: t.MaxFPS 30, {rate} frames per second',
                                '[Warm] done, quitting']
    assert result['ok'] is True and result['max_fps'] == '30'
    assert rate == pytest.approx(1 / FRAME_S, abs=0.5)


def test_a_limit_something_else_removed_is_seen_at_the_end(monkeypatch, tmp_path):
    """#786: the end is read from Unreal, not from what was asked for."""
    editor = Editor(monkeypatch, tmp_path, max_fps=30).start()
    editor.cvar = '0'
    assert editor.finish()['max_fps'] == '0'


def test_without_a_limit_the_script_does_logs_and_reports_nothing_of_it(monkeypatch, tmp_path):
    """#786: Windows. No console command, log line or result key is about a limit."""
    editor = Editor(monkeypatch, tmp_path).start()
    result = editor.finish()
    assert [text for text in editor.did if 'sg.' not in text] == ['Scalability 4', 'load the map', 'Scalability 4',
                                                                  ALL_SHADERS, ALL_SHADERS, FINISH, FINISH, 'quit']
    assert editor.logs == [f'[Warm] {text}' for text in (
        'scalability 4', '0 deformers loaded', 'level loaded', 'scalability 4', 'stepping frames 0 to 48 (2 visits)',
        'frame 0', 'all shaders of frame 0 began', 'all shaders of frame 0 took 0.0 s', 'frame 24', 'stepped through',
        'all shaders of frame 24 began', 'all shaders of frame 24 took 0.0 s',
        'finish 1 began', 'finish 1 took 0.0 s', 'finish 2 began',
        'finish 2 took 0.0 s', 'done, quitting')]
    assert list(result) == ['ok', 'error', 'visits', 'deformers', 'script_s', 'python', 'finishes', 'quiet',
                            'shaders_left_out']


@pytest.mark.parametrize('platform, expected', [(LINUX, 30), (WINDOWS, None)])
def test_only_linux_limits_the_warm_up(monkeypatch, platform, expected):
    """#786."""
    pin_system(monkeypatch, platform)
    assert warmup_frame_limit.limit() == expected


def warm(monkeypatch, tmp_path, max_fps, results):
    """A job's warm-ups, one per item of ``results`` (what the script writes; ``None``: nothing)."""
    monkeypatch.setattr(system_table, 'current', lambda: replace(system_table.WINDOWS, warmup_max_fps=max_fps))
    flow, runner = ue_flow(tmp_path)
    prep, launch, left = flow.prep(), runner.launch, iter(results)

    def writing(*args, **kwargs):
        body = next(left)
        if body is not None:
            text = body if isinstance(body, str) else json.dumps(body)
            flow.job.warmup_result.write_text(text, encoding='utf-8')
        return launch(*args, **kwargs)
    runner.launch = writing
    for attempt in range(1, len(results) + 1):
        flow.warm_up(prep, attempt)
    return json.loads(flow.job.warmup_params.read_text(encoding='utf-8')), flow.summary


IN_FORCE = {'ok': True, 'max_fps': '30', 'frames_per_second': 29.8}


LIMIT = "The warm-up's limit of 30 frames per second"
HARMLESS = 'The render itself is not affected.'


@pytest.mark.parametrize('results, value, warnings', [
    ([IN_FORCE], '30', ()),
    ([{**IN_FORCE, 'max_fps': '0', 'frames_per_second': 118.4}], '0',
     (f'{LIMIT} was not in force (118.4 drawn). {HARMLESS}',)),
    ([{**IN_FORCE, 'frames_per_second': 60}], '30', (f'{LIMIT} was not in force (60 drawn). {HARMLESS}',)),
    ([IN_FORCE, None], 'unknown', (f'{LIMIT} could not be confirmed. {HARMLESS}',)),
], ids=['in force', 'removed', 'ignored by a project with a fixed frame rate', 'a second warm-up without a result'])
def test_the_summary_says_whether_the_limit_was_in_force(monkeypatch, tmp_path, results, value, warnings):
    """#786: only the frames drawn show that Unreal kept the limit, a missing value is not "in force", and an earlier
    warm-up's result never speaks for a later one."""
    params, summary = warm(monkeypatch, tmp_path, 30, results)
    assert params['max_fps'] == 30 and summary.get('warmup_max_fps') == value
    assert summary.warnings() == warnings


@pytest.mark.parametrize('body', [
    {**IN_FORCE, 'max_fps': '\ud800'}, {**IN_FORCE, 'max_fps': '30\nmade up', 'frames_per_second': '30\nmade up'},
    '[' * 200000,
], ids=['a lone surrogate', 'a line break', 'deep nesting'])
def test_what_a_project_writes_into_the_result_never_fails_the_job_or_reaches_the_log(
        monkeypatch, tmp_path, caplog, body):
    """#786: the project's own code can write the result file."""
    _params, summary = warm(monkeypatch, tmp_path, 30, [body])
    assert summary.get('warmup_max_fps') == 'unknown' and 'made up' not in summary.text() + caplog.text
    assert summary.warnings() == (f'{LIMIT} could not be confirmed. {HARMLESS}',)


def test_without_a_limit_the_parameters_and_the_summary_hold_nothing_new(monkeypatch, tmp_path):
    """#786: Windows."""
    params, summary = warm(monkeypatch, tmp_path, None, [{'ok': True}])
    assert list(params) == ['schema', 'job_id', 'mode', 'map', 'sequence', 'frames', 'camera_cut_starts', 'step_frames',
                            'step_seconds', 'hold_seconds', 'time_limit_s', 'scalability', 'result_path', 'only_frames']
    assert not {'warmup_max_fps', 'warmup_frames_per_second'} & set(re.findall(r'(\w+)=', summary.text()))
    assert not summary.warnings()

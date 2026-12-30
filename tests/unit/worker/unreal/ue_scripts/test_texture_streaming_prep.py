# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Texture streaming switched on in the farm's copies of a preset (#732): the prep script and
``sethlans_texture_streaming.py`` against the stub ``unreal`` module.

The params are the ones the worker writes, with the one key a forced job adds. Checked on the copies
themselves: every copy has ``Fully Load`` before it is saved, its other Game Overrides values stay, and the
artist's preset is never touched.
"""
import copy
import json
import runpy
import shutil
import sys

import pytest

from sethlans_worker_agent.unreal_executor import job_dir, queue_prep, sequence_prep, texture_streaming
from tests.unit.worker.unreal import _ue_stub as ue
from tests.unit.worker.unreal._executor_fakes import params
from tests.unit.worker.unreal.sequence._pieces import audio_params, piece_params
from tests.unit.worker.unreal.ue_scripts.test_range_prep import CUTS, PRESET, SCRIPT, SEQ, legacy

STREAMING = ue.MoviePipelineTextureStreamingMethod
PILOT_COPIES = [f'/Game/_SethlansFarm/Job42/MRG_Job42_{i}' for i in range(4)]
SETS_CVAR = "The preset sets r.TextureStreaming itself, so Sethlans cannot switch texture streaming on for it."
CANNOT = ("Sethlans could not switch texture streaming on: the preset's Game Overrides are missing, switched off or of "
          "another class.")
NOT_HELD = "Texture streaming did not stay on in the farm's copy of the preset."


class Derived(ue.MoviePipelineGameOverrideSetting):
    """A project's own class: the executor adds its transient setting, with streaming off, next to it."""


def overrides(mode=STREAMING.DISABLED, cls=ue.MoviePipelineGameOverrideSetting, **props):
    return cls(texture_streaming=mode, **props)


def cvar_setting(*names, enabled=True):
    return ue.MoviePipelineConsoleVariableSetting([(name, 1.0, enabled) for name in names])


def asked(world, path):
    """The start commands of the copy's enabled console variable settings, in the order Unreal runs them."""
    return [command for s in world['assets'][path].settings if isinstance(s, ue.MoviePipelineConsoleVariableSetting)
            and s.is_enabled() for command in s.props['start_console_commands']]


def pilot():
    return params(kind='pilot')


def run(tmp_path, monkeypatch, preset, p, forced=True, scripts_dir=None, change=None):
    """``world['at_save']``: each saved copy's Game Overrides as they were when it was saved."""
    world = {'assets': {PRESET: preset, SEQ: ue.Sequence(0, 1000, [CUTS])}, 'at_save': []}
    module = ue.make_unreal(world)
    save = module.EditorAssetLibrary.save_loaded_asset

    def saving(asset, only_dirty):
        if isinstance(asset, ue.MoviePipelinePrimaryConfig):
            found = asset.find_setting_by_class(ue.MoviePipelineGameOverrideSetting, True)
            world['at_save'].append(found and found.props['texture_streaming'])
        return save(asset, only_dirty)
    module.EditorAssetLibrary.save_loaded_asset = saving
    if change is not None:
        change(module)
    monkeypatch.setitem(sys.modules, 'unreal', module)
    build = sequence_prep.range_params if p.is_piece else sequence_prep.audio_params if p.is_audio \
        else queue_prep.prep_params
    project = [tmp_path / 'project'] if p.is_audio else []
    data = build(p, 'D:\\c\\j\\42-x\\output', str(tmp_path / 'result.json'), scripts_dir or str(job_dir.SCRIPTS_SOURCE),
                 *project)
    if forced:
        data[texture_streaming.PREP_KEY] = True
    (tmp_path / 'params.json').write_text(json.dumps(data), encoding='utf-8')
    monkeypatch.setenv('SETHLANS_UE_JOB_PARAMS', str(tmp_path / 'params.json'))
    error = None
    try:
        runpy.run_path(SCRIPT, run_name='sethlans_prep')
    except Exception as exc:  # the script re-raises whatever failed it
        error = exc
    return json.loads((tmp_path / 'result.json').read_text(encoding='utf-8')), error, world


def game_overrides(world, path):
    found = [s for s in world['assets'][path].settings if isinstance(s, ue.MoviePipelineGameOverrideSetting)]
    assert len(found) == 1
    return found[0]


class TestForced:

    @pytest.mark.parametrize('setting', [overrides(), None], ids=['disabled-streaming', 'no-game-overrides'])
    def test_every_copy_of_a_pilot_streams_when_it_is_saved(self, tmp_path, monkeypatch, setting):
        """#732: streaming set to Disabled, and a preset without Game Overrides (MRQ then adds its own, disabled)."""
        preset = legacy(*([setting] if setting else []))
        result, error, world = run(tmp_path, monkeypatch, preset, pilot())
        assert error is None and result['queue_jobs'] == 4, result
        assert world['at_save'] == [STREAMING.FULLY_LOAD] * 4
        for path in PILOT_COPIES:
            assert game_overrides(world, path).props['texture_streaming'] == STREAMING.FULLY_LOAD
        assert (result['game_overrides'], result['texture_streaming']) == ('preset', 'fully_load')  # read from the copies
        assert result['warnings'] == [] and 'streaming_possible' not in result
        # The artist's preset: still what it was.
        kept = [s for s in preset.settings if isinstance(s, ue.MoviePipelineGameOverrideSetting)]
        assert [s.props['texture_streaming'] for s in kept] == ([STREAMING.DISABLED] if setting else [])
        assert preset not in world['saved']

    def test_every_other_game_override_stays(self, tmp_path, monkeypatch):
        setting = overrides(first_other_value=False, second_other_value=7)
        before = copy.deepcopy(setting.props)
        _result, error, world = run(tmp_path, monkeypatch, legacy(setting), pilot())
        assert error is None
        assert game_overrides(world, PILOT_COPIES[0]).props == {**before, 'texture_streaming': STREAMING.FULLY_LOAD}
        assert setting.props == before

    @pytest.mark.parametrize('p', [piece_params, audio_params], ids=['piece', 'sound'])
    def test_a_piece_and_a_sound_job_stream_on_top_of_their_own_edits(self, tmp_path, monkeypatch, p):
        result, error, world = run(tmp_path, monkeypatch, legacy(overrides()), p())
        assert error is None, result
        assert world['at_save'] == [STREAMING.FULLY_LOAD] and result['texture_streaming'] == 'fully_load'
        out = world['assets'][PILOT_COPIES[0]].find_setting_by_class(ue.MoviePipelineOutputSetting)
        assert out.props['handle_frame_count'] == 0  # the picture or sound edit ran too

    def test_a_console_variable_setting_that_names_others_is_no_hindrance(self, tmp_path, monkeypatch):
        preset = legacy(overrides(), cvar_setting('r.TextureStreamingOther'))
        _result, error, _world = run(tmp_path, monkeypatch, preset, pilot())
        assert error is None


class TestAsked:
    """#826: every copy of a memory test lets Unreal print whether streaming is on, after the preset's own settings."""

    def test_a_preset_without_console_variables(self, tmp_path, monkeypatch):
        preset = legacy(overrides())
        _result, error, world = run(tmp_path, monkeypatch, preset, pilot())
        assert error is None
        assert [asked(world, path) for path in PILOT_COPIES] == [['r.TextureStreaming']] * 4  # a bare name only prints
        assert preset.find_setting_by_class(ue.MoviePipelineConsoleVariableSetting, True) is None

    def test_it_comes_after_the_presets_own_commands_and_keeps_them(self, tmp_path, monkeypatch):
        setting = ue.MoviePipelineConsoleVariableSetting([('r.Other', 1.0, True)],
                                                         start_console_commands=['r.TextureStreaming 0', 'stat none'])
        _result, error, world = run(tmp_path, monkeypatch, legacy(overrides(), setting), pilot())
        assert error is None
        assert asked(world, PILOT_COPIES[3]) == ['r.TextureStreaming 0', 'stat none', 'r.TextureStreaming']
        assert setting.props['start_console_commands'] == ['r.TextureStreaming 0', 'stat none']  # the artist's preset

    def test_a_switched_off_setting_stays_off(self, tmp_path, monkeypatch):
        """Switching it on would apply its values to the render."""
        off = ue.MoviePipelineConsoleVariableSetting([('r.Other', 1.0, True)], disabled=True)
        _result, error, world = run(tmp_path, monkeypatch, legacy(overrides(), off), pilot())
        assert error is None and asked(world, PILOT_COPIES[0]) == ['r.TextureStreaming']
        found = [s for s in world['assets'][PILOT_COPIES[0]].settings
                 if isinstance(s, ue.MoviePipelineConsoleVariableSetting)]
        assert [(s.is_enabled(), len(s.entries), len(s.props['start_console_commands'])) for s in found] == \
            [(False, 1, 0), (True, 0, 1)]

    @pytest.mark.parametrize('p,forced', [(piece_params, True), (audio_params, True), (pilot, False)],
                             ids=['piece', 'sound', 'ordinary-test'])
    def test_no_other_job_gets_it(self, tmp_path, monkeypatch, p, forced):
        _result, error, world = run(tmp_path, monkeypatch, legacy(overrides()), p(), forced=forced)
        assert error is None and asked(world, PILOT_COPIES[0]) == []

    def test_a_command_that_does_not_hold(self, tmp_path, monkeypatch):
        monkeypatch.setattr(ue.MoviePipelineConsoleVariableSetting, 'set_editor_property', lambda self, name, value: None)
        result, error, world = run(tmp_path, monkeypatch, legacy(overrides()), pilot())
        assert error is not None and world['at_save'] == []
        assert result['error'] == ("The farm's copy of the preset did not keep the command that shows whether texture "
                                   "streaming is on.")


class TestRefused:
    """#732: a reason in plain fixed text, nothing saved, and not the project's failure: a machine whose own test
    fitted renders the same frames without the change."""

    def _refused(self, tmp_path, monkeypatch, preset, message, **kwargs):
        result, error, world = run(tmp_path, monkeypatch, preset, pilot(), **kwargs)
        assert error is not None and result['ok'] is False and result['error'] == message
        assert 'kind' not in result and world['at_save'] == [] and preset not in world['saved']

    @pytest.mark.parametrize('name', ['r.TextureStreaming', 'R.TEXTURESTREAMING'])
    def test_a_preset_that_sets_the_console_variable_itself(self, tmp_path, monkeypatch, name):
        self._refused(tmp_path, monkeypatch, legacy(overrides(), cvar_setting('r.Other', name)), SETS_CVAR)

    @pytest.mark.parametrize('setting', [overrides(disabled=True), overrides(cls=Derived)], ids=['switched-off', 'derived'])
    def test_game_overrides_that_cannot_carry_it(self, tmp_path, monkeypatch, setting):
        self._refused(tmp_path, monkeypatch, legacy(setting), CANNOT)
        assert setting.props['texture_streaming'] == STREAMING.DISABLED

    def test_unreal_that_adds_no_setting(self, tmp_path, monkeypatch):
        real = ue.MoviePipelinePrimaryConfig.find_or_add_setting_by_class
        monkeypatch.setattr(ue.MoviePipelinePrimaryConfig, 'find_or_add_setting_by_class', lambda self, cls, *args: (
            None if cls is ue.MoviePipelineGameOverrideSetting else real(self, cls, *args)))
        self._refused(tmp_path, monkeypatch, legacy(), CANNOT)

    def test_a_value_that_does_not_hold(self, tmp_path, monkeypatch):
        monkeypatch.setattr(ue.MoviePipelineGameOverrideSetting, 'set_editor_property', lambda self, name, value: None)
        self._refused(tmp_path, monkeypatch, legacy(overrides()), NOT_HELD)

    def test_a_movie_render_graph(self, tmp_path, monkeypatch):
        self._refused(tmp_path, monkeypatch, ue.graph(), "Texture streaming can only be switched on for a Movie Render "
                                                         "Queue preset; this one is a Movie Render Graph.")

    def test_an_unreal_without_the_name_says_which(self, tmp_path, monkeypatch):
        """No fallback: a missing Unreal name fails the prep and is named."""
        def without(module):
            monkeypatch.delattr(module, 'MoviePipelineGameOverrideSetting')
        self._refused(tmp_path, monkeypatch, legacy(), "Unreal prep pass failed (AttributeError: no "
                                                       "MoviePipelineGameOverrideSetting).", change=without)


class TestPossible:
    """#732, #787: a job without it says whether a second test with streaming on could change anything."""

    def _possible(self, tmp_path, monkeypatch, preset, p=None):
        result, error, world = run(tmp_path, monkeypatch, preset, p or pilot(), forced=False)
        assert error is None, result
        assert STREAMING.FULLY_LOAD not in world['at_save']  # nothing is switched on
        return result.get('streaming_possible')

    @pytest.mark.parametrize('settings,possible', [
        ([], True),                                                       # MRQ's own: streaming off
        ([overrides()], True),
        ([overrides(STREAMING.NONE)], False),                             # the project's setting: on already
        ([overrides(disabled=True)], False),                              # keeps MRQ's own out and does nothing
        ([overrides(cls=Derived)], False),
        ([overrides(), cvar_setting('r.texturestreaming')], False),
        ([overrides(), cvar_setting('r.TextureStreaming', enabled=False)], True),   # that entry is not applied
    ], ids=['none', 'off', 'unchanged', 'switched-off', 'derived', 'cvar', 'cvar-entry-off'])
    def test_a_legacy_preset(self, tmp_path, monkeypatch, settings, possible):
        assert self._possible(tmp_path, monkeypatch, legacy(*settings)) is possible

    def test_fully_load_already(self, tmp_path, monkeypatch):
        result, _error, _world = run(tmp_path, monkeypatch, legacy(overrides(STREAMING.FULLY_LOAD)), pilot(), forced=False)
        assert result['streaming_possible'] is False

    def test_a_graph_never(self, tmp_path, monkeypatch):
        assert self._possible(tmp_path, monkeypatch, ue.graph(overrides=[ue.overrides_node(streaming=True)])) is False

    @pytest.mark.parametrize('p', [lambda: params(frame=10), piece_params, audio_params], ids=['frame', 'piece', 'sound'])
    def test_every_render_answers_too(self, tmp_path, monkeypatch, p):
        """#787: a render can need more memory than its test found, so its report carries the answer as well."""
        assert self._possible(tmp_path, monkeypatch, legacy(overrides()), p()) is True

    @pytest.mark.parametrize('p', [lambda: params(frame=10), piece_params, audio_params], ids=['frame', 'piece', 'sound'])
    @pytest.mark.parametrize('fault', ['no module', 'no name', 'error'])
    def test_a_question_that_fails_never_fails_a_render(self, tmp_path, monkeypatch, p, fault):
        """#787: the answer is then not known; one line in the log says why, without a path."""
        result, error, world = self._broken(tmp_path, monkeypatch, p(), fault)
        assert error is None and result['ok'] is True and result['queue_asset'], result
        assert 'streaming_possible' not in result and result['warnings'] == []
        [line] = [line for line in world['logs'] if 'texture streaming' in line]
        assert line.startswith('[SethlansPrep] ') and str(tmp_path) not in line

    @pytest.mark.parametrize('fault', ['no module', 'no name', 'error'])
    def test_it_still_fails_a_memory_test(self, tmp_path, monkeypatch, fault):
        result, error, _world = self._broken(tmp_path, monkeypatch, pilot(), fault)
        assert error is not None and result['ok'] is False

    @staticmethod
    def _broken(tmp_path, monkeypatch, p, fault):
        scripts = tmp_path / 'scripts'
        shutil.copytree(job_dir.SCRIPTS_SOURCE, scripts, ignore=shutil.ignore_patterns('__pycache__'))
        script = scripts / job_dir.STREAMING_SCRIPT
        if fault == 'no module':
            script.unlink()
        elif fault == 'no name':
            script.write_text(script.read_text(encoding='utf-8').replace(
                'unreal.MoviePipelineGameOverrideSetting', 'unreal.NoSuchName'), encoding='utf-8')
        else:
            script.write_text(script.read_text(encoding='utf-8') + (
                '\n\ndef possible(*_args):\n    raise RuntimeError(__file__)\n'), encoding='utf-8')
        return run(tmp_path, monkeypatch, legacy(overrides()), p, forced=False, scripts_dir=str(scripts))

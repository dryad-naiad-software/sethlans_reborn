# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The prep script's ``prepare_audio`` mode and the audio edits module against the stub ``unreal`` module (sequence
rendering FR-SA-2, U-4). The params are the ones the worker writes (``sequence_prep.audio_params``):
image outputs off, the audio output kept with the farm's file name, 128x72, 2 temporal samples, the range from
``r0``; the artist's preset is never touched.
"""
import ast
import json
import runpy
import sys

import pytest

from sethlans_worker_agent.unreal_executor import job_dir, sequence_prep
from tests.unit.worker.unreal import _ue_stub as ue
from tests.unit.worker.unreal.sequence._pieces import audio_params
from tests.unit.worker.unreal.ue_scripts.test_range_prep import CUTS, DUP, PRESET, SEQ, legacy, piece_params
from tests.unit.worker.unreal.ue_scripts.test_range_prep import run as run_pictures

SCRIPT = str(job_dir.SCRIPTS_SOURCE / job_dir.PREP_SCRIPT)
AUDIO_PATH = job_dir.SCRIPTS_SOURCE / job_dir.AUDIO_EDITS_SCRIPT


def run(tmp_path, monkeypatch, preset, scripts_dir=None):
    world = {'assets': {PRESET: preset, SEQ: ue.Sequence(0, 1000, [CUTS], rate=(30000, 1001))}}
    monkeypatch.setitem(sys.modules, 'unreal', ue.make_unreal(world))
    data = sequence_prep.audio_params(audio_params(), 'D:\\c\\j\\42-x\\output', str(tmp_path / 'result.json'),
                                      scripts_dir or str(job_dir.SCRIPTS_SOURCE), tmp_path / 'project')
    (tmp_path / 'params.json').write_text(json.dumps(data), encoding='utf-8')
    monkeypatch.setenv('SETHLANS_UE_JOB_PARAMS', str(tmp_path / 'params.json'))
    error = None
    try:
        runpy.run_path(SCRIPT, run_name='sethlans_prep')
    except Exception as exc:  # the script re-raises whatever failed it
        error = exc
    return json.loads((tmp_path / 'result.json').read_text(encoding='utf-8')), error, world


def _sampling(**props):
    return ue.MovieGraphSamplingMethodNode(**{'override_temporal_sample_count': True, 'temporal_sample_count': 8,
                                              **props})


def audio_graph(audio=(None,), sampling=(None,), exr=False):
    outputs = [ue.MovieGraphAudioOutputNode(disabled=bool(d)) for d in audio]
    if exr:
        outputs.append(ue.MovieGraphImageSequenceOutputNode_EXR())
    return ue.graph(extra_outputs=outputs, overrides=[_sampling(disabled=bool(d)) for d in sampling])


class TestGraph:

    def test_the_audio_only_duplicate(self, tmp_path, monkeypatch):
        preset = audio_graph(exr=True)
        result, error, world = run(tmp_path, monkeypatch, preset)
        assert error is None and result['ok'] is True, result
        assert result['frame_rate'] == [30000, 1001] and result['queue_jobs'] == 1
        dup = world['assets'][DUP]
        png, audio, exr = dup.branches['DefaultLayer'][-3:]
        assert png.is_disabled() and exr.is_disabled() and not audio.is_disabled()
        assert (audio.props['override_file_name_format'], audio.props['file_name_format']) == \
            (True, 'sethlans_42.{frame_number}')
        assert not dup.branches['DefaultLayer'][1].is_disabled()  # the render pass is kept: MRG needs image data
        waits, globals_, sampling = dup.branches['Globals'][:3]
        assert waits.props['flush_asset_compiler'] and waits.props['flush_shader_compiler']  # sounds are assets too (#808)
        assert (globals_.props['custom_playback_range_start'].value, globals_.props['custom_playback_range_end'].value) \
            == (92, 280)
        size = globals_.props['output_resolution'].resolution
        assert globals_.props['override_output_resolution'] and (size.x, size.y) == (128, 72)
        assert (globals_.props['handle_frame_count'], globals_.props['zero_pad_frame_numbers']) == (0, 4)
        assert (sampling.props['override_temporal_sample_count'], sampling.props['temporal_sample_count']) == (True, 2)
        assert preset.branches['Globals'][1].props['temporal_sample_count'] == 8  # the artist's preset is untouched
        assert world['saved'][0] is dup and preset not in world['saved']

    def test_a_disabled_audio_node_is_enabled_on_the_copy(self, tmp_path, monkeypatch):
        preset = audio_graph(audio=(True,))
        result, error, world = run(tmp_path, monkeypatch, preset)
        assert error is None and not world['assets'][DUP].branches['DefaultLayer'][-1].is_disabled()
        assert preset.branches['DefaultLayer'][-1].is_disabled()

    @pytest.mark.parametrize('preset,message', [
        (lambda: ue.graph(overrides=[_sampling()]), "The preset has no audio output node; add one to render sound."),
        (lambda: audio_graph(audio=(None, None)), "The preset has 2 audio output nodes that could render; keep "
                                                  "exactly one enabled to render sound."),
        (lambda: audio_graph(sampling=()), "The preset has no enabled sampling node to set 2 temporal samples; "
                                           "add one to render sound."),
        (lambda: audio_graph(sampling=(True,)), "The preset has no enabled sampling node to set 2 temporal samples; "
                                                "add one to render sound."),
    ], ids=['no-audio-node', 'two-audio-nodes', 'no-sampling-node', 'disabled-sampling-node'])
    def test_presets_the_audio_job_cannot_use(self, tmp_path, monkeypatch, preset, message):
        result, error, world = run(tmp_path, monkeypatch, preset())
        assert error is not None and result['error'] == message and world['saved'] == []


def path_tracer_graph(*nodes):
    return ue.graph(passes=0, extra_outputs=[ue.MovieGraphAudioOutputNode(), *nodes], overrides=[_sampling()])


class TestPathTracer:
    """#741: for the temporal denoiser a graph renders Frame Count more frames after each shot and records sound
    during them, so the sound copy has none; without a path tracer node there is nothing to set (``TestGraph``)."""

    @pytest.mark.parametrize('disabled', [(False, True), (True, False)], ids=['overriding-renders', 'default-renders'])
    def test_no_frame_after_a_shot_on_every_path_tracer_node(self, tmp_path, monkeypatch, disabled):
        """The node that does not override it counts too: UE then uses the class default, 2."""
        nodes = [ue.MovieGraphPathTracerRenderPassNode(override_frame_count=True, frame_count=3, spatial_sample_count=8),
                 ue.MovieGraphPathTracerRenderPassNode()]
        for node, off in zip(nodes, disabled):
            node.set_disabled(off)
        before = [dict(node.props) for node in nodes]
        result, error, world = run(tmp_path, monkeypatch, path_tracer_graph(*nodes))
        assert error is None and result['ok'] is True, result
        copies = world['assets'][DUP].branches['DefaultLayer'][-2:]
        assert [node.props for node in copies] == [{**props, 'override_frame_count': True, 'frame_count': 0}
                                                   for props in before]
        assert tuple(node.is_disabled() for node in copies) == disabled  # the pass stays on: MRG needs image data
        assert [node.props for node in nodes] == before  # the artist's preset is untouched

    def test_the_picture_copy_keeps_the_frame_count(self, tmp_path, monkeypatch):
        """The temporal denoiser of the rendered pictures is the artist's choice."""
        node = ue.MovieGraphPathTracerRenderPassNode(override_frame_count=True, frame_count=3)
        node.pins = {'FrameCount': 4}
        result, error, world = run_pictures(tmp_path, monkeypatch, ue.graph(passes=0, extra_outputs=[node]), piece_params())
        assert error is None and result['ok'] is True, result
        copy = world['assets'][DUP].branches['DefaultLayer'][-1]
        assert (copy.props, copy.pins) == (node.props, {'FrameCount': 4}) and node.props['frame_count'] == 3

    @pytest.mark.parametrize('pins,left', [({'FrameCount': 3}, {}), ({'FrameCount': None}, {}),
                                           ({'SpatialSampleCount': 8, 'FrameCount': 3}, {'SpatialSampleCount': 8}),
                                           ({'SpatialSampleCount': 8}, {'SpatialSampleCount': 8})],
                             ids=['wired', 'not-wired', 'with-another-pin', 'only-another-pin'])
    def test_a_frame_count_pin_goes_on_the_copy(self, tmp_path, monkeypatch, pins, left):
        """What is wired to the pin wins over the value set on the node. Un-exposing a property that is not exposed
        is an error in UE (and in the stub), so the last case also shows it is not tried."""
        node = ue.MovieGraphPathTracerRenderPassNode()
        node.pins = dict(pins)
        result, error, world = run(tmp_path, monkeypatch, path_tracer_graph(node))
        assert error is None and result['ok'] is True, result
        copy = world['saved'][0].branches['DefaultLayer'][-1]
        assert (copy.pins, copy.props['override_frame_count'], copy.props['frame_count']) == (left, True, 0)
        assert (node.pins, node.props['frame_count']) == (pins, 2)  # the artist's preset is untouched

    def test_a_frame_count_pin_that_stays_fails(self, tmp_path, monkeypatch):
        """A wired value must never win unseen; the preset is the cause, so other machines do not try it again."""
        node = ue.MovieGraphPathTracerRenderPassNode()
        node.pins = {'FrameCount': 3}
        monkeypatch.setattr(ue.MovieGraphNode, 'unpromote_property_from_pin', lambda self, name: None)
        result, error, world = run(tmp_path, monkeypatch, path_tracer_graph(node))
        assert error is not None and result['error'] == (
            "The preset's path tracer still exposes Frame Count as a pin on the sound job's copy, so the sound could be "
            "too long. Stop exposing it in the preset to render sound.")
        assert result['kind'] == 'project' and world['saved'] == []


SETS = ("The preset sets {name}, which changes how sounds end and repeat; the sound job cannot see the preset's "
        "value. Remove it from the preset to render sound.")


class TestSoundCvars:
    """#283 review: the export reads these CVars before the render; a preset that sets them itself is refused."""

    @pytest.mark.parametrize('name', ['Sequencer.Audio.UsePlayUntilFinished', 'sequencer.audio.userepeating'])
    def test_a_set_console_variable_node_refuses_the_audio_job(self, tmp_path, monkeypatch, name):
        node = ue.MovieGraphSetCVarValueNode(override_name=True, name=name, override_value=True, value=0.0)
        preset = audio_graph()
        preset.branches['Globals'].append(node)
        result, error, world = run(tmp_path, monkeypatch, preset)
        wanted = 'Sequencer.Audio.UsePlayUntilFinished' if 'Finished' in name else 'Sequencer.Audio.UseRepeating'
        assert error is not None and result['error'] == SETS.format(name=wanted) and world['saved'] == []

    def test_a_node_that_decides_how_the_sound_begins_is_disabled_on_the_copy_only(self, tmp_path, monkeypatch):
        """#834: it would win over the farm's value during the render; the preset's other variables stay."""
        name = 'MovieRenderPipeline.AudioLatencyCompensationFrames'
        preset = audio_graph()
        preset.branches['Globals'] += [
            ue.MovieGraphSetCVarValueNode(override_name=True, name=text, override_value=True, value=7.0)
            for text in (f' {name.lower()} ', 'r.Other.Thing')]
        result, error, world = run(tmp_path, monkeypatch, preset)
        assert error is None and result['ok'] is True, result

        def disabled(graph):
            return [n.is_disabled() for n in graph.branches['Globals'] if isinstance(n, ue.MovieGraphSetCVarValueNode)]
        assert disabled(world['assets'][DUP]) == [True, False] and disabled(preset) == [False, False]

    def test_a_legacy_console_variable_refuses_and_a_disabled_one_does_not(self, tmp_path, monkeypatch):
        cv = ue.MoviePipelineConsoleVariableSetting(entries=[('Sequencer.Audio.UseRepeating', 0.0, True)])
        result, error, _world = run(tmp_path, monkeypatch, legacy(cv))
        assert error is not None and result['error'] == SETS.format(name='Sequencer.Audio.UseRepeating')
        off = ue.MoviePipelineConsoleVariableSetting(entries=[('Sequencer.Audio.UseRepeating', 0.0, False)])
        result, error, _world = run(tmp_path, monkeypatch, legacy(off))
        assert error is None and result['ok'] is True, result


class TestLegacy:

    def test_the_wave_output_is_added_and_every_image_output_disabled(self, tmp_path, monkeypatch):
        preset = legacy(ue.MoviePipelineImageSequenceOutput_EXR())
        result, error, world = run(tmp_path, monkeypatch, preset)
        assert error is None and result['ok'] is True, result
        settings = world['assets'][DUP].settings
        waves = [s for s in settings if isinstance(s, ue.MoviePipelineWaveOutput)]
        images = [s for s in settings if isinstance(s, (ue.MoviePipelineImageSequenceOutput_PNG,
                                                        ue.MoviePipelineImageSequenceOutput_EXR))]
        assert len(waves) == 1 and waves[0].is_enabled() and waves[0].props['file_name_format_override'] == ''
        assert images and not any(s.is_enabled() for s in images)
        out = settings[0].props
        assert (out['output_resolution'].x, out['output_resolution'].y) == (128, 72)
        assert (out['custom_start_frame'], out['custom_end_frame'], out['file_name_format']) == \
            (92, 280, 'sethlans_42.{frame_number}')
        assert (out['handle_frame_count'], out['frame_number_offset'], out['output_frame_step']) == (0, 0, 1)
        aa, = [s for s in settings if isinstance(s, ue.MoviePipelineAntiAliasingSetting)]
        assert aa.is_enabled() and aa.props['temporal_sample_count'] == 2  # added with the class defaults
        assert aa.props['use_camera_cut_for_warm_up'] is False  # #731
        assert not [s for s in preset.settings if isinstance(s, ue.MoviePipelineWaveOutput)]

    def test_an_existing_wave_output_and_anti_aliasing_setting_are_reused(self, tmp_path, monkeypatch):
        wave = ue.MoviePipelineWaveOutput(file_name_format_override='{shot_name}', disabled=True)
        aa = ue.MoviePipelineAntiAliasingSetting(temporal_sample_count=15, spatial_sample_count=4)
        result, error, world = run(tmp_path, monkeypatch, legacy(wave, aa))
        assert error is None, result
        settings = world['assets'][DUP].settings
        wave_dup, aa_dup = settings[3], settings[4]
        assert wave_dup.is_enabled() and wave_dup.props['file_name_format_override'] == ''
        assert (aa_dup.props['temporal_sample_count'], aa_dup.props['spatial_sample_count']) == (2, 4)
        assert len(settings) == 6 and isinstance(settings[5], ue.MoviePipelineGameOverrideSetting)  # added (#844)

    @pytest.mark.parametrize('disabled,used', [((False,), 0), ((True,), 0), ((True, False), 1)],
                             ids=['enabled', 'disabled-only', 'disabled-before-the-enabled-one'])
    def test_the_sound_copy_does_not_warm_up_on_the_camera_cut(self, tmp_path, monkeypatch, disabled, used):
        """#731: with it on, the sound runs ahead at every cut. Off on the setting the copy renders with (a disabled
        only one is enabled for the temporal samples); the rest of it and the artist's preset stay as they are."""
        preset = legacy(*[ue.MoviePipelineAntiAliasingSetting(disabled=d, temporal_sample_count=8, spatial_sample_count=4,
                                                              use_camera_cut_for_warm_up=True) for d in disabled])
        result, error, world = run(tmp_path, monkeypatch, preset)
        assert error is None and result['ok'] is True, result
        original = [s for s in preset.settings if isinstance(s, ue.MoviePipelineAntiAliasingSetting)]
        dup = [s for s in world['assets'][DUP].settings if isinstance(s, ue.MoviePipelineAntiAliasingSetting)]
        assert len(dup) == len(original) and dup[used].is_enabled()
        assert dup[used].props == {**original[used].props, 'temporal_sample_count': 2, 'use_camera_cut_for_warm_up': False}
        assert all(s.props['use_camera_cut_for_warm_up'] is True for s in original)
        assert [not s.is_enabled() for s in original] == list(disabled) and preset not in world['saved']


class TestModule:

    def test_it_imports_only_unreal_and_never_saves(self):
        text = AUDIO_PATH.read_text(encoding='utf-8')
        tree = ast.parse(text)
        imported = [a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names]
        assert imported == ['unreal']
        assert not {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} & {'sys', '__import__', 'exec', 'open'}
        for call in ('save_loaded_asset', 'duplicate_asset', 'save_asset'):
            assert call not in text, call

    def test_the_prep_loads_it_by_file_path_in_audio_mode_only(self, tmp_path, monkeypatch):
        text = (job_dir.SCRIPTS_SOURCE / job_dir.PREP_SCRIPT).read_text(encoding='utf-8')
        assert 'AUDIO = "sethlans_audio_edits"' in text and 'load_required(AUDIO, "audio edits", "AudioEditsError")' in text
        scripts = tmp_path / 'scripts'
        scripts.mkdir()
        for name in (job_dir.FACTS_SCRIPT, job_dir.SHOTS_SCRIPT, job_dir.EDITS_SCRIPT):
            (scripts / name).write_bytes((job_dir.SCRIPTS_SOURCE / name).read_bytes())
        result, error, _world = run(tmp_path, monkeypatch, audio_graph(), scripts_dir=str(scripts))
        assert error is not None and result['error'] == "The audio edits module did not load (FileNotFoundError)."
        assert str(tmp_path) not in json.dumps(result)

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A stub of UE 5.8's ``unreal`` Python module, just enough to run the worker's
UE scripts (``ue_scripts/``) outside Unreal: Movie Render Graph presets,
level sequences with camera-cut and shot tracks, the asset library and the
queue. ``make_unreal(world)`` returns the module; ``world`` holds the assets
and records what the script did. The legacy preset and the base pieces live
in ``_ue_stub_mrq``, the render passes in ``_ue_stub_passes``, the graph and
its wiring in ``_ue_stub_graph``; all are re-exported here.
"""
import copy
import os
import types
from pathlib import Path

from tests.unit.worker.unreal import _ue_stub_audio, _ue_stub_seq, _ue_stub_whole
from tests.unit.worker.unreal._ue_stub_mrq import (  # noqa: F401 - re-exported for the tests
    LEGACY_CLASSES, FrameRate, MovieGraphNode, MoviePipelineAntiAliasingSetting, MoviePipelineGameOverrideSetting,
    MoviePipelineImageSequenceOutput_PNG, MoviePipelineOutputBase, MoviePipelineOutputSetting,
    MoviePipelinePrimaryConfig, MoviePipelineRenderPass, MoviePipelineTextureStreamingMethod, Struct, _Props, _Strict,
    size)
from tests.unit.worker.unreal._ue_stub_graph import (  # noqa: F401 - re-exported for the tests
    GRAPH_CLASSES, UNCONNECTED, MovieGraphBranchNode, MovieGraphConfig, MovieGraphSelectNode)
from tests.unit.worker.unreal._ue_stub_passes import (  # noqa: F401 - re-exported for the tests
    PASS_CLASSES, MovieGraphBurnInNode, MovieGraphDeferredRenderPassNode, MovieGraphImagePassBaseNode,
    MovieGraphPathTracerRenderPassNode, MovieGraphRenderPassNode, MovieGraphUIRendererNode)
from tests.unit.worker.unreal._ue_stub_audio import (  # noqa: F401 - re-exported for the tests
    AudioSection, Binding, MoviePipelineWaveOutput, MovieSceneAudioTrack, Sound)
from tests.unit.worker.unreal._ue_stub_seq import (  # noqa: F401 - re-exported for the tests
    SEQ_LEGACY_CLASSES, MovieGraphApplyCVarPresetNode, MovieGraphNamedResolution, MovieGraphSetCVarValueNode,
    MoviePipelineCameraSetting, MoviePipelineConsoleVariableSetting, MoviePipelineImageSequenceOutput_EXR, resolved_size)


CONFIG_DIR = Path(__file__).resolve().parents[3] / 'assets' / 'unreal_config'  # BaseEngine.ini's sequence default
# UE 5.8.4's defaults of the CVars the scripts read (MovieSceneAudioSection.cpp:30, :50); ``world['cvars']`` wins.
CVAR_DEFAULTS = {'Sequencer.Audio.UseRepeating': '1', 'Sequencer.Audio.UsePlayUntilFinished': '0'}


class MovieGraphGlobalOutputSettingNode(_Strict, MovieGraphNode):
    """UE 5.8.4's graph node, as far as discovery reads it: no frame-step property (reported absent, U-1)."""
    DEFAULTS = {'output_resolution': MovieGraphNamedResolution(),  # the 1080p (FHD) profile, as UE builds it
                'override_output_resolution': False, 'output_frame_rate': FrameRate(24),
                'override_output_frame_rate': False, 'zero_pad_frame_numbers': 4,
                'override_zero_pad_frame_numbers': False, 'frame_number_offset': 0,
                'override_frame_number_offset': False, 'handle_frame_count': 0, 'override_handle_frame_count': False,
                'adapt_resolution': 'DISABLED', 'override_adapt_resolution': False}


class MovieGraphSamplingMethodNode(_Strict, MovieGraphNode):
    DEFAULTS = {'override_temporal_sample_count': False, 'temporal_sample_count': 1}


class MovieGraphGlobalGameOverridesNode(_Strict, MovieGraphNode):
    """``MovieGraphGlobalGameOverrides.h`` with the class defaults of ``MovieGraphGlobalGameOverrides.cpp``."""
    DEFAULTS = {'override_soft_game_mode_override': False, 'soft_game_mode_override': 'MoviePipelineGameMode',
                'override_scalability_quality_level': False, 'scalability_quality_level': types.SimpleNamespace(value=4),
                'override_disable_texture_streaming': False, 'disable_texture_streaming': False,
                'override_flush_asset_compiler': False, 'flush_asset_compiler': False,
                'override_flush_shader_compiler': False, 'flush_shader_compiler': False,
                'override_flush_level_streaming': False, 'flush_level_streaming': False,
                'override_flush_streaming_managers': False, 'flush_streaming_managers': False,
                'override_flush_grass_streaming': False, 'flush_grass_streaming': False}


class MovieGraphFileOutputNode(MovieGraphNode):
    pass


class MovieGraphAudioOutputNode(MovieGraphFileOutputNode):  # UE 5.8.4: a file output node (MovieGraphAudioOutputNode.h)
    pass


class MovieGraphSubgraphNode(MovieGraphNode):
    pass


class MovieGraphImageSequenceOutputNode_PNG(MovieGraphFileOutputNode):
    pass


class MovieGraphImageSequenceOutputNode_EXR(MovieGraphFileOutputNode):
    pass


class MovieGraphRenderLayerNode(MovieGraphNode):
    pass


class MovieGraphCameraSettingNode(_Strict, MovieGraphNode):
    DEFAULTS = {'override_shutter_timing': False, 'shutter_timing': 'FRAME_CENTER'}  # 5.8.4: no shutter angle


class TimeWarp:
    """UE 5.8.4's ``MovieSceneTimeWarpVariant``: ``to_fixed_play_rate()`` gives the rate; a curve gives 1.0 (the
    engine only logs an error); ``broken`` makes it unreadable."""

    def __init__(self, play_rate=1.0, curve=False, broken=False):
        self.play_rate, self.curve, self.broken = play_rate, curve, broken

    def to_fixed_play_rate(self):
        if self.broken:
            raise RuntimeError('unreadable')
        return 1.0 if self.curve else self.play_rate


class Section:
    def __init__(self, start, end, sequence=None, offset_ticks=0, active=True, row=0, time_scale=None):
        self.start, self.end, self.sequence, self.active, self.row = start, end, sequence, active, row
        self.parameters = Struct(start_frame_offset=Struct(value=offset_ticks), time_scale=time_scale or TimeWarp())

    def get_editor_property(self, name):
        return getattr(self, name)

    def get_row_index(self):
        return self.row

    def get_start_frame(self):
        return self.start

    def get_end_frame(self):
        return self.end

    def is_active(self):
        return self.active

    def get_sequence(self):
        return self.sequence


class Track:
    """No mute or eval-disabled accessor: UE 5.8.4 does not expose them to Python (probe)."""

    def __init__(self, sections):
        self.sections = sections

    def get_sections(self):
        return self.sections


class MovieSceneCameraCutTrack(Track):
    pass


class MovieSceneCinematicShotTrack(Track):
    pass


class MovieSceneSubTrack(Track):
    pass


class Sequence:
    def __init__(self, start, end, tracks=(), rate=24, ticks=24000, name='Seq', bindings=(), cls='LevelSequence'):
        self.start, self.end, self.tracks, self.rate, self.ticks, self.name = start, end, list(tracks), rate, ticks, name
        self.bindings, self.cls = list(bindings), cls

    def get_class(self):
        return types.SimpleNamespace(get_name=lambda: self.cls)

    def get_bindings(self):
        return self.bindings

    def get_display_rate(self):
        return FrameRate(*self.rate) if isinstance(self.rate, tuple) else FrameRate(self.rate)

    def get_tick_resolution(self):
        return FrameRate(self.ticks)

    def get_playback_start(self):
        return self.start

    def get_playback_end(self):
        return self.end

    def get_tracks(self):
        return self.tracks

    def get_name(self):
        return self.name


class Queue:
    def __init__(self):
        self.jobs = []

    def allocate_new_job(self, cls):
        job = types.SimpleNamespace(graph=None, origin=None, author='')
        job.set_graph_preset = lambda preset: setattr(job, 'graph', preset)
        job.set_preset_origin = lambda preset: setattr(job, 'origin', preset)
        self.jobs.append(job)
        return job


def make_unreal(world):
    """``world``: {'assets': {path: object}, 'cvars': {name: value}, 'existing_root': bool}."""
    world.setdefault('saved', [])
    world.setdefault('logs', [])
    world.setdefault('queues', [])
    world.setdefault('order', [])  # what was loaded, in this order
    module = types.ModuleType('unreal')
    for cls in (FrameRate, MovieGraphNode, MovieGraphGlobalOutputSettingNode, MovieGraphGlobalGameOverridesNode,
                MovieGraphFileOutputNode, MovieGraphImageSequenceOutputNode_PNG, MovieGraphRenderLayerNode,
                MovieSceneCameraCutTrack, MovieSceneCinematicShotTrack, MovieSceneSubTrack, MovieGraphSubgraphNode,
                MovieGraphImageSequenceOutputNode_EXR,
                MovieGraphAudioOutputNode, MovieGraphSamplingMethodNode,
                MovieGraphCameraSettingNode) + GRAPH_CLASSES + PASS_CLASSES + LEGACY_CLASSES + SEQ_LEGACY_CLASSES:
        setattr(module, cls.__name__, cls)
    _ue_stub_seq.install(module)
    _ue_stub_audio.install(module, world)
    _ue_stub_whole.install(module, world)
    module.get_default_object = lambda cls: cls()  # a fresh instance holds the class defaults
    module.MoviePipelineTextureStreamingMethod = MoviePipelineTextureStreamingMethod
    module.log = world['logs'].append
    module.MovieGraphSequenceRangeType = types.SimpleNamespace(CUSTOM='custom')
    module.MovieSceneCompletionMode = types.SimpleNamespace(
        KEEP_STATE='KEEP_STATE', RESTORE_STATE='RESTORE_STATE', PROJECT_DEFAULT='PROJECT_DEFAULT')
    module.MovieGraphAspectRatioAdaptBehavior = types.SimpleNamespace(DISABLED='DISABLED', AUTOMATIC='AUTOMATIC')
    module.Paths = types.SimpleNamespace(  # UBlueprintPathsLibrary (ScriptName Paths): the config folders UE reads
        project_config_dir=lambda: world.get('project_config', str(CONFIG_DIR / 'project')),
        engine_config_dir=lambda: world.get('engine_config', str(CONFIG_DIR / 'engine')),
        convert_relative_path_to_full=lambda path, base='': os.path.abspath(os.path.join(base, path)))
    module.MovieGraphSequencePlaybackRangeBound = lambda: Struct(type=None, value=None)
    module.DirectoryPath = lambda path: Struct(path=path)
    module.SoftObjectPath = lambda path: path
    module.MoviePipelineQueue = Queue
    module.MoviePipelineExecutorJob = object
    module.load_asset = lambda path: world['order'].append(path) or world['assets'].get(path)

    def duplicate(src, dst):
        if world.get('duplicate_fails'):
            return None  # the engine could not make the copy
        dup = copy.deepcopy(world['assets'][src])
        world['assets'][dst] = dup
        return dup

    def create_asset(name, root, cls, factory):
        queue = cls()
        world['queues'].append((f"{root}/{name}", queue))
        return queue

    def save_loaded_asset(asset, only_if_is_dirty):
        if isinstance(asset, _ue_stub_whole.Wave):
            return _ue_stub_whole.save(world, asset, only_if_is_dirty)
        world['saved'].append(asset)
        return True
    module.EditorAssetLibrary = types.SimpleNamespace(
        does_directory_exist=lambda root: world.get('existing_root', False),
        list_assets=lambda root, recursive, folders: ['x'] if world.get('existing_root') else [],
        duplicate_asset=duplicate, save_loaded_asset=save_loaded_asset)
    module.AssetToolsHelpers = types.SimpleNamespace(
        get_asset_tools=lambda: types.SimpleNamespace(create_asset=create_asset))
    module.SystemLibrary = types.SimpleNamespace(
        get_console_variable_string_value=lambda name: str(world.get('cvars', {}).get(name, '')),
        get_console_variable_bool_value=lambda name: bool(int(world.get('cvars', {}).get(name, CVAR_DEFAULTS.get(name, 0)))))
    return module


def overrides_node(scalability=None, streaming=None, disabled=False):
    """A Global Game Overrides node; ``None`` leaves that value un-overridden (UE's ``bOverride_*`` false)."""
    return MovieGraphGlobalGameOverridesNode(
        override_scalability_quality_level=scalability is not None,
        scalability_quality_level=types.SimpleNamespace(value=4 if scalability is None else scalability),
        override_disable_texture_streaming=streaming is not None, disable_texture_streaming=bool(streaming),
        disabled=disabled)


def graph(layers=1, passes=1, png=True, extra_outputs=(), subgraphs=(), scalability=None, overrides=()):
    nodes = {'Globals': [MovieGraphGlobalOutputSettingNode()], 'DefaultLayer': []}
    if scalability is not None:
        nodes['Globals'].append(overrides_node(scalability=scalability))
    nodes['Globals'].extend(overrides)
    for index in range(layers):
        nodes['DefaultLayer'].append(MovieGraphRenderLayerNode(layer_name=f'l{index}'))
    for _ in range(passes):
        nodes['DefaultLayer'].append(MovieGraphRenderPassNode())
    if png:
        nodes['DefaultLayer'].append(MovieGraphImageSequenceOutputNode_PNG())
    nodes['DefaultLayer'].extend(extra_outputs)
    return MovieGraphConfig(nodes, subgraphs)


def shot(start, end, inner_cuts, inner_start=0, offset_frames=0, name='Seq', active=True, inner_tracks=(), **section):
    """A shot section whose sub-sequence has its own camera cuts (24 fps, 24,000 ticks); ``section``: row, scale."""
    tracks = [MovieSceneCameraCutTrack([Section(s, e) for s, e in inner_cuts])] + list(inner_tracks)
    sub = Sequence(inner_start, inner_start + 10000, tracks, name=name)
    return Section(start, end, sequence=sub, offset_ticks=offset_frames * 1000, active=active, **section)

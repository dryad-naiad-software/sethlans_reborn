# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#844: the sound copy of a preset does not flush Unreal's streaming, which would throw away parts of a sound that
still wait to be loaded; on a busy computer the sound then falls silent. The artist's preset is never changed.
"""
import pytest

from tests.unit.worker.unreal import _ue_stub as ue
from tests.unit.worker.unreal.ue_scripts.test_audio_prep import audio_graph, run
from tests.unit.worker.unreal.ue_scripts.test_range_prep import DUP, legacy, piece_params, run as run_pictures

FLUSH, WARNING = 'flush_streaming_managers', 'could not switch off Flush Streaming Managers'
Setting = ue.MoviePipelineGameOverrideSetting


class OwnSetting(Setting):
    pass


def _settings(world):
    return [s for s in world['assets'][DUP].settings if isinstance(s, Setting)]


class TestLegacy:

    def test_without_the_setting_it_is_added_with_the_class_defaults(self, tmp_path, monkeypatch):
        result, _error, world = run(tmp_path, monkeypatch, legacy())
        own, = _settings(world)
        assert own.props == {**Setting.DEFAULTS, FLUSH: False} and own.is_enabled() and result['warnings'] == []

    def test_the_presets_own_keeps_everything_else(self, tmp_path, monkeypatch):
        mine = Setting(texture_streaming='FULLY_LOAD')
        _result, _error, world = run(tmp_path, monkeypatch, legacy(mine))
        assert [s.props for s in _settings(world)] == [{'texture_streaming': 'FULLY_LOAD', FLUSH: False}]
        assert mine.props[FLUSH] is True

    def test_a_switched_off_one_stays_off_and_one_is_added(self, tmp_path, monkeypatch):
        _result, _error, world = run(tmp_path, monkeypatch, legacy(Setting(disabled=True)))
        assert [(s.is_enabled(), s.props[FLUSH]) for s in _settings(world)] == [(False, True), (True, False)]

    def test_a_derived_one_is_the_one_the_renderer_takes(self, tmp_path, monkeypatch):
        result, _error, world = run(tmp_path, monkeypatch, legacy(OwnSetting()))
        assert [(type(s), s.props[FLUSH]) for s in _settings(world)] == [(OwnSetting, False)] and result['warnings'] == []

    def test_a_missing_property_fails_by_name(self, tmp_path, monkeypatch):
        mine = Setting()
        del mine.props[FLUSH]
        result, _error, _world = run(tmp_path, monkeypatch, legacy(mine))
        assert result['ok'] is False and f'no property {FLUSH}' in result['error']

    def test_a_picture_copy_keeps_the_flush(self, tmp_path, monkeypatch):
        _result, _error, world = run_pictures(tmp_path, monkeypatch, legacy(Setting()), piece_params())
        assert [s.props[FLUSH] for s in _settings(world)] == [True]


class TestGraph:

    @pytest.mark.parametrize('pins', [{}, {'bFlushStreamingManagers': True}], ids=['set', 'wired'])
    def test_a_node_that_flushes_does_not_on_the_copy(self, tmp_path, monkeypatch, pins):
        node = ue.MovieGraphGlobalGameOverridesNode(override_flush_streaming_managers=True, flush_streaming_managers=True)
        node.pins = dict(pins)
        preset = audio_graph()
        preset.branches['Globals'].append(node)
        result, _error, world = run(tmp_path, monkeypatch, preset)
        copies = [n for n in world['assets'][DUP].branches['Globals'] if isinstance(n, ue.MovieGraphGlobalGameOverridesNode)]
        assert result['ok'] is True and result['warnings'] == [] and copies
        assert all((n.pins, n.props[FLUSH]) == ({}, False) for n in copies)
        assert node.props[FLUSH] is True and node.pins == pins

    def test_a_pin_that_stays_is_a_warning(self, tmp_path, monkeypatch):
        node = ue.MovieGraphGlobalGameOverridesNode()
        node.pins = {'bFlushStreamingManagers': True}
        monkeypatch.setattr(ue.MovieGraphNode, 'unpromote_property_from_pin', lambda self, name: None)
        preset = audio_graph()
        preset.branches['Globals'].append(node)
        result, _error, _world = run(tmp_path, monkeypatch, preset)
        assert result['ok'] is True and [WARNING in text for text in result['warnings']] == [True]


Overrides = ue.MovieGraphGlobalGameOverridesNode
OFF, ON = (True, False), (True, True)  # (its override flag, its value)
OTHERS = ('flush_level_streaming', 'flush_asset_compiler', 'flush_shader_compiler', 'flush_grass_streaming')
NOT_FOR_SOUND = 'False (a sound job never waits for it)'


def _own(value):
    return Overrides(override_flush_streaming_managers=True, flush_streaming_managers=value)


def _copy(world, name):
    return [(n.props['override_' + name], n.props[name])
            for n in world['assets'][DUP].get_nodes_for_branch(Overrides, 'Globals', False)]


def _said(world, name=FLUSH):
    return [line.split(': ', 1)[1] for line in world['logs'] if line.startswith(f'[SethlansPrep] {name}: ')]


class TestBesideTheWaitsOfAGraph:
    """#844 with #816: the farm switches the waits of a graph copy on, for sound too, but never the one that drops parts of
    a sound. The log names that setting once, with the value the copy has."""

    @pytest.mark.parametrize('nodes', [(), (Overrides(),), (_own(True),), (_own(False),), (Overrides(), _own(True)),
                                       (Overrides(disabled=True),)],
                             ids=['no node', 'unset', 'on', 'off', 'two nodes', 'only a disabled one'])
    def test_the_sound_copy_waits_for_all_but_streamed_data(self, tmp_path, monkeypatch, nodes):
        preset = audio_graph()
        preset.branches['Globals'].extend(nodes)
        result, _error, world = run(tmp_path, monkeypatch, preset)
        assert result['ok'] is True and result['warnings'] == []
        assert set(_copy(world, FLUSH)) == {OFF} and _said(world) == [NOT_FOR_SOUND]
        for name in OTHERS:
            assert ON in _copy(world, name) and [text.split(' ')[0] for text in _said(world, name)] == ['True']

    @pytest.mark.parametrize('nodes', [(), (Overrides(),)], ids=['no node', 'unset'])
    def test_the_picture_copy_waits_for_streamed_data_too(self, tmp_path, monkeypatch, nodes):
        result, _error, world = run_pictures(tmp_path, monkeypatch, ue.graph(overrides=nodes), piece_params())
        assert result['ok'] is True and _copy(world, FLUSH) == [ON]
        assert [text.split(' ')[0] for text in _said(world)] == ['True']

    def test_a_pin_that_stays_is_named_in_the_log(self, tmp_path, monkeypatch):
        node = Overrides()
        node.pins = {'bFlushStreamingManagers': True}
        monkeypatch.setattr(ue.MovieGraphNode, 'unpromote_property_from_pin', lambda self, name: None)
        preset = audio_graph()
        preset.branches['Globals'].append(node)
        _result, _error, world = run(tmp_path, monkeypatch, preset)
        assert _said(world) == ['a pin of the preset, which could not be taken off']

    def test_a_movie_render_queue_preset_says_it_too(self, tmp_path, monkeypatch):
        _result, _error, world = run(tmp_path, monkeypatch, legacy())
        assert _said(world) == [NOT_FOR_SOUND]

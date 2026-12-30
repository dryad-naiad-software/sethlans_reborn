# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A graph preset waits for materials that Unreal still prepares (#808) and for levels, streamed textures and grass that it
still loads (#816): the prep switches the "Flush ..." settings on in the farm's copy, only where the preset leaves them
unset, and logs what the copy has.
A copy without the node that holds them gets one.
"""
import pytest

from tests.unit.worker.unreal import _ue_stub as ue
from tests.unit.worker.unreal.test_ue_scripts import PRESET, poc_assets, run

LEVELS, ASSETS, SHADERS, STREAMED, GRASS = NAMES = (
    'flush_level_streaming', 'flush_asset_compiler', 'flush_shader_compiler', 'flush_streaming_managers',
    'flush_grass_streaming')
FARM = 'True (set by the farm)'
DUP = '/Game/_SethlansFarm/Job42/MRG_Job42_0'
Node = ue.MovieGraphGlobalGameOverridesNode


def prepared(tmp_path, monkeypatch, *nodes, mode='prepare'):
    """``(the copy's nodes as (override flag, value) per setting, what the log says per setting)``."""
    before = [dict(node.props) for node in nodes]
    result, error, world = run(tmp_path, monkeypatch, poc_assets(overrides=nodes), mode=mode)
    assert error is None and result['ok'] is True and result['warnings'] == []
    assert [node.props for node in nodes] == before and world['assets'][PRESET].branches['Globals'][1:] == list(nodes)
    dup = world['assets'][DUP]
    copies = dup.get_nodes_for_branch(Node, 'Globals', False)
    said = [line.split(': ', 1)[1] for name in NAMES for line in world['logs'] if line.startswith(f'[SethlansPrep] {name}: ')]
    return [[(n.props.get('override_' + name), n.props.get(name)) for name in NAMES] for n in copies], said


ON, UNSET = (True, True), (False, False)
ALL_ON, ALL_UNSET, ALL_FARM = [ON] * len(NAMES), [UNSET] * len(NAMES), [FARM] * len(NAMES)


def but(usual, name, other):
    """``usual``, a list in the order of ``NAMES``, with ``other`` for ``name``."""
    return [other if each == name else value for each, value in zip(NAMES, usual)]


@pytest.mark.parametrize('mode', ['prepare', 'prepare_pilot'])
def test_what_the_preset_leaves_unset_is_switched_on(tmp_path, monkeypatch, mode):
    """#808, #816: in the farm's copy only; the preset is never written. A memory test renders with the same settings, which
    matters most for grass."""
    assert prepared(tmp_path, monkeypatch, Node(), mode=mode) == ([ALL_ON], ALL_FARM)


def test_a_value_without_its_override_flag_is_unset(tmp_path, monkeypatch):
    """#808: Unreal does not use such a value."""
    assert prepared(tmp_path, monkeypatch, Node(**{SHADERS: True})) == ([ALL_ON], ALL_FARM)


@pytest.mark.parametrize('name,value', [(ASSETS, True), *((name, False) for name in NAMES)])
def test_a_setting_of_the_preset_is_respected(tmp_path, monkeypatch, name, value):
    """#808, #816: each setting by itself, so a preset that switched the wait for grass off to save graphics memory keeps
    that; one node that sets it is enough, on whichever node Unreal asks first."""
    first, second = Node(), Node(**{'override_' + name: True, name: value})
    nodes, said = prepared(tmp_path, monkeypatch, first, second)
    assert nodes == [but(ALL_ON, name, UNSET), but(ALL_ON, name, (True, value))]
    assert said == but(ALL_FARM, name, f"{value} (the preset's own)")


def test_a_disabled_node_sets_nothing_and_is_not_changed(tmp_path, monkeypatch):
    """#808: Unreal skips it, so the setting counts as unset."""
    off = Node(disabled=True, **{'override_' + ASSETS: True, ASSETS: False})
    assert prepared(tmp_path, monkeypatch, off, Node()) == ([but(ALL_UNSET, ASSETS, (True, False)), ALL_ON], ALL_FARM)


@pytest.mark.parametrize('name,pin', [(ASSETS, 'bFlushAssetCompiler'), (GRASS, 'bFlushGrassStreaming')])
def test_a_setting_shown_as_a_pin_is_left_alone(tmp_path, monkeypatch, name, pin):
    """#808, #816: what is wired to the pin decides."""
    node = Node()
    node.pins = {pin: None}
    nodes, said = prepared(tmp_path, monkeypatch, node)
    assert nodes == [but(ALL_ON, name, UNSET)] and said == but(ALL_FARM, name, 'a pin of the preset, left as it is')


@pytest.mark.parametrize('nodes', [(), (Node(disabled=True),)], ids=['none', 'only a disabled one'])
def test_a_graph_without_an_enabled_node_gets_one_in_the_copy(tmp_path, monkeypatch, nodes):
    """#808: a graph built from an empty one has no such node. The new one overrides these settings and nothing else,
    and what was on Globals is still connected, with the farm's output folder and frame range."""
    copies, said = prepared(tmp_path, monkeypatch, *nodes)
    assert copies == [ALL_ON] + [ALL_UNSET] * len(nodes) and said == ['True (node added by the farm)'] * len(NAMES)


def test_the_added_node_leaves_the_rest_of_globals_as_it_was(tmp_path, monkeypatch):
    """#808."""
    _result, _error, world = run(tmp_path, monkeypatch, poc_assets(overrides=[ue.MovieGraphSamplingMethodNode()]))
    dup = world['assets'][DUP]
    added, output, sampling = dup.get_nodes_for_branch(ue.MovieGraphNode, 'Globals', False)
    assert [type(node) for node in (added, output, sampling)] == [
        Node, ue.MovieGraphGlobalOutputSettingNode, ue.MovieGraphSamplingMethodNode]
    assert output.props['output_directory'].path == 'D:\\c\\j\\42-x\\output'
    assert output.props['custom_playback_range_start'].value == 1000 and world['saved'][0] is dup
    assert {name for name, value in added.props.items() if name.startswith('override_') and value} == {
        'override_soft_game_mode_override', *('override_' + name for name in NAMES)}
    assert added.props['soft_game_mode_override'] is None  # the map keeps its own game mode, as without the node


def failed(tmp_path, monkeypatch, *nodes):
    result, error, world = run(tmp_path, monkeypatch, poc_assets(overrides=nodes))
    assert error is not None and result['ok'] is False and 'kind' not in result and world['saved'] == []
    return result['error']


def _cut_off(self, _target, cls, pin):
    self.branches[pin] = [cls()]
    return self.branches[pin][0]


@pytest.mark.parametrize('insert', [_cut_off, lambda *_args: None], ids=['the old chain is cut off', 'no node'])
def test_a_failed_connection_ends_the_prep(tmp_path, monkeypatch, insert):
    """#808: without the old chain the frames would go to another folder, over another range."""
    monkeypatch.setattr(ue.MovieGraphConfig, 'insert_before', insert)
    assert failed(tmp_path, monkeypatch) == "Could not add a Global Game Overrides node to the farm's copy of the preset."


def test_nothing_on_globals_is_refused_before_a_node_is_added(tmp_path, monkeypatch):
    """#808: such a graph has no Global Output Settings node, which the farm needs."""
    assets = poc_assets()
    assets[PRESET].branches['Globals'] = []
    result, _error, world = run(tmp_path, monkeypatch, assets)
    assert (result['error'], result['kind']) == ('Preset has no Global Output Settings node.', 'project')
    assert world['assets'][DUP].branches['Globals'] == []


@pytest.mark.parametrize('name', NAMES)
def test_a_name_unreal_does_not_have_ends_the_prep(tmp_path, monkeypatch, name):
    """#808: never a render that silently does not wait."""
    monkeypatch.setattr(Node, 'DEFAULTS', {k: v for k, v in Node.DEFAULTS.items() if name not in k})
    assert 'AttributeError' in failed(tmp_path, monkeypatch, Node())


@pytest.mark.parametrize('lost', [ASSETS, 'override_' + GRASS])
def test_a_value_unreal_does_not_keep_ends_the_prep(tmp_path, monkeypatch, lost):
    """#808: a value or its override flag that reads back as off."""
    keep = Node.set_editor_property
    monkeypatch.setattr(Node, 'set_editor_property', lambda self, name, value: keep(self, name, value and name != lost))
    said = f"Unreal did not keep {lost.removeprefix('override_')} on the farm's copy of the preset."
    assert failed(tmp_path, monkeypatch, Node()) == said


@pytest.mark.parametrize('lost', ['soft_game_mode_override', 'override_soft_game_mode_override'])
def test_an_added_node_that_would_change_the_game_mode_ends_the_prep(tmp_path, monkeypatch, lost):
    """#808: Movie Render Queue's game mode in place of the map's can change the picture."""
    keep = Node.set_editor_property
    monkeypatch.setattr(Node, 'set_editor_property', lambda self, name, value: name == lost or keep(self, name, value))
    assert failed(tmp_path, monkeypatch) == "Unreal did not keep the map's game mode on the farm's copy of the preset."

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The layers of a graph preset are counted per output, also when a chain ends without a connection to the graph's Inputs
node (#758): Unreal's ``get_nodes_for_branch`` then lists the nodes of the later outputs too, and one layer was refused
as two. The prep script runs against the stub ``unreal`` module, whose graph does the same.
"""
import pytest

from tests.unit.worker.unreal import _ue_stub as ue
from tests.unit.worker.unreal._executor_fakes import params
from tests.unit.worker.unreal.ue_scripts._discovery import run_list
from tests.unit.worker.unreal.ue_scripts.test_range_prep import CUTS, PRESET, run as run_prep

OPEN = ue.UNCONNECTED


def settings():
    return [ue.MovieGraphGlobalOutputSettingNode(), ue.MovieGraphImageSequenceOutputNode_PNG()]


def layer(passes=1):
    return [ue.MovieGraphRenderLayerNode(), *(ue.MovieGraphDeferredRenderPassNode() for _ in range(passes))]


def open_globals():
    return ue.MovieGraphConfig({'Globals': [*settings(), OPEN], 'layer': layer()})


def shared_layer():
    """Two outputs with an output node each, wired to the same Render Layer node: Unreal renders each output."""
    shared = [*layer(), OPEN]
    return ue.MovieGraphConfig({'Globals': [*settings(), OPEN],
                                'a': [ue.MovieGraphImageSequenceOutputNode_PNG(), *shared],
                                'b': [ue.MovieGraphImageSequenceOutputNode_PNG(), *shared]})


def shared_settings():
    """The first and the last output begin with the same node: Unreal lists the last one from the first one on."""
    shared = [*settings(), OPEN]
    return ue.MovieGraphConfig({'Globals': shared, 'a': [*layer(), OPEN], 'b': shared})


def same_nodes_twice():
    """Two outputs wired to the same first node, with nothing in front."""
    shared = [ue.MovieGraphDeferredRenderPassNode(), ue.MovieGraphRenderLayerNode()]
    return ue.MovieGraphConfig({'Globals': [*settings(), OPEN], 'a': shared, 'b': shared})


def test_the_stub_goes_on_into_the_later_outputs_only():
    """#758: the walk of UE 5.8.4 (``MovieGraphConfig.cpp:1542-1604``); the fix rests on this order."""
    a, b, c = (ue.MovieGraphGlobalOutputSettingNode(name=name) for name in 'abc')
    graph = ue.MovieGraphConfig({'Globals': [a, OPEN], 'one': [b, OPEN], 'two': [c]})
    listed = [graph.get_nodes_for_branch(ue.MovieGraphNode, name, False) for name in graph.get_branch_names()]
    assert listed == [[a, b, c], [b, c], [c]]


@pytest.mark.parametrize('graph', [
    open_globals,
    lambda: ue.MovieGraphConfig({'Globals': [*settings(), *layer(), OPEN]}),
    shared_settings,
], ids=['open-globals-and-one-layer', 'only-globals', 'first-node-shared-around-the-layer'])
def test_one_layer_is_accepted_when_a_chain_ends_open(tmp_path, monkeypatch, graph):
    """#758: the prep makes its queue, and the copy renders what the preset holds."""
    result, error, world = run_prep(tmp_path, monkeypatch, graph(), params(frame=50))
    assert error is None and result['ok'] is True, result
    (_path, queue), = world['queues']
    assert queue.jobs[0].graph in world['saved'] and queue.jobs[0].graph is not world['assets'][PRESET]


@pytest.mark.parametrize('graph,layers', [
    (lambda: ue.MovieGraphConfig({'Globals': [*settings(), OPEN], 'a': [*layer(), OPEN], 'b': [*layer(), OPEN]}), 2),
    (lambda: ue.MovieGraphConfig({'Globals': [*settings(), OPEN], 'layer': layer(passes=2)}), 2),
    (shared_layer, 2),
    (same_nodes_twice, 2),
], ids=['two-layers', 'two-renderers-in-one-layer', 'two-outputs-share-a-layer', 'two-outputs-with-the-same-nodes'])
def test_several_layers_stay_refused_with_their_real_number(tmp_path, monkeypatch, graph, layers):
    """#758: the open ends add nothing to the number, and a node several outputs share counts for each of them."""
    result, error, _world = run_prep(tmp_path, monkeypatch, graph(), params(frame=50))
    assert error is not None and result['ok'] is False and result['kind'] == 'project'
    assert result['error'] == f'Preset renders {layers} layers; phase 1 supports one.'
    assert 'queue_asset' not in result  # nothing is rendered


def test_discovery_reports_the_one_layer(tmp_path, monkeypatch):
    """#758: the shot list tells the person whether the preset's layers fit; it uses the same count."""
    result, error, _world = run_list(tmp_path, monkeypatch, open_globals(), ue.Sequence(0, 1000, [CUTS]))
    assert error is None and result['preset_facts']['layers_ok'] is True, result

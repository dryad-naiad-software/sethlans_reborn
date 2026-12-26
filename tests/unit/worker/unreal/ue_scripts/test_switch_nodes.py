# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A graph preset with a Branch or Select node is refused before anything is read, copied or saved (#743): Unreal's
``get_nodes_for_branch`` lists only the first path through such a node, so the farm's changes and checks would miss
the settings on the others. The prep script runs against the stub ``unreal`` module, whose graph has that limit.
"""
import pytest

from tests.unit.worker.unreal import _ue_stub as ue
from tests.unit.worker.unreal._executor_fakes import params
from tests.unit.worker.unreal.ue_scripts._discovery import run_list
from tests.unit.worker.unreal.ue_scripts.test_range_prep import CUTS, PRESET, SEQ
from tests.unit.worker.unreal.ue_scripts.test_texture_streaming_prep import run as run_prep

Branch, Select = ue.MovieGraphBranchNode, ue.MovieGraphSelectNode


def named(name):
    return ue.MovieGraphGlobalOutputSettingNode(name=name)


def listed(chain, outputs=('Globals',)):
    """The names of the nodes Unreal's own call lists for the first of ``outputs``, each of which has ``chain``."""
    graph = ue.MovieGraphConfig({output: chain for output in outputs})
    return [n.props.get('name') or type(n).__name__[len('MovieGraph'):-len('Node')]
            for n in graph.get_nodes_for_branch(ue.MovieGraphNode, outputs[0], False)]


A, A2, B, C, UP = (named(n) for n in ('A', 'A2', 'B', 'C', 'UP'))


@pytest.mark.parametrize('chain,expected', [
    ([A, A2, B], ['A', 'A2', 'B']),
    ([Branch([('True', [A, A2]), ('False', [B])])], ['Branch', 'A', 'A2']),
    ([Select([('b', [B]), ('a', [A]), ('Default', [C])])], ['Select', 'B']),
    ([Branch([('True', []), ('False', [B])])], ['Branch']),
    ([Branch([('True', [A]), ('False', [Select([('Default', [B])])])])], ['Branch', 'A']),
    ([C, Branch([('True', [A, UP]), ('False', [B, UP])])], ['C', 'Branch', 'A', 'UP']),
    ([Branch([('True', [A, ue.UNCONNECTED]), ('False', [B])])], ['Branch', 'A', 'B']),
    ([Select([('x', [A]), ('Globals', [B])])], ['Select', 'A', 'B']),
], ids=['straight', 'branch', 'select-pin-order', 'first-pin-to-input', 'nested-in-the-second-path', 'shared-upstream',
        'first-path-unconnected', 'pin-named-like-the-output'])
def test_the_stub_lists_what_unreal_lists(chain, expected):
    """#743: the walk of UE 5.8.4 (``MovieGraphConfig.cpp:1542-1604``); a stub that lists every node hid the bug."""
    assert listed(chain) == expected


def layer():
    return [ue.MovieGraphRenderLayerNode(), ue.MovieGraphDeferredRenderPassNode()]


def preset(globals_end=(), layers=(None,)):
    """A graph preset; ``globals_end`` ends the Globals chain, ``layers`` holds one chain per render layer output."""
    chains = {'Globals': [ue.MovieGraphGlobalOutputSettingNode(), ue.MovieGraphImageSequenceOutputNode_PNG(),
                          ue.MovieGraphAudioOutputNode(), ue.MovieGraphSamplingMethodNode(), *globals_end]}
    chains.update({f'layer{i}': chain or layer() for i, chain in enumerate(layers)})
    return ue.MovieGraphConfig(chains)


def switched_layers():
    """One Branch per render layer output: the layer on one side, nothing (straight to the Inputs node) on the other."""
    return [[Branch([('True', layer()), ('False', [])])] for _ in range(3)]


def refused(result, error, world, found):
    assert error is not None and result['ok'] is False and result['kind'] == 'project', result
    remedy, end, _details = result['error'].partition("send that copy.")
    assert remedy.startswith(f"The preset has a Branch or Select node ({found}), which the farm cannot use yet. ")
    assert end and len(remedy + end) <= 200  # a memory test's reason is cut there
    assert not {'preset_kind', 'game_overrides', 'playback_range', 'shots', 'queue_asset'} & set(result)
    assert (world['saved'], world['queues'], set(world['assets'])) == ([], [], {PRESET, SEQ})


def test_every_prep_refuses_a_branch_per_render_layer(tmp_path, monkeypatch):
    """#743: nothing is copied or saved, and the message is not the one about several render layers. Every kind of
    render, sound job and memory test goes through this one check."""
    refused(*run_prep(tmp_path, monkeypatch, preset(layers=switched_layers()), params(), forced=False), 'Branch')


@pytest.mark.parametrize('graph,found', [
    (lambda: preset(layers=[None, [Select([('Default', layer())])]]), 'Select'),
    (lambda: preset([Branch([('True', [Select([('a', [named('A')])])]), ('False', [])])]), 'Branch, Select'),
    (lambda: preset([Branch([('True', [named('A')]), ('False', [Select([('a', [named('B')])])])])]), 'Branch'),
    (lambda: preset([Select([('a', [named('A')]), ('Default', [named('B')])], disabled=True)]), 'Select'),
], ids=['select-on-the-last-output', 'nested', 'nested-in-the-second-path', 'disabled'])
def test_discovery_refuses_every_wiring(tmp_path, monkeypatch, graph, found):
    """#743: the first such node on an output is always listed, wherever it stands. A disabled one is refused too: when
    its first path never reaches the Inputs node, paths Unreal does not follow are listed as well."""
    refused(*run_list(tmp_path, monkeypatch, graph(), ue.Sequence(0, 1000, [CUTS])), found)

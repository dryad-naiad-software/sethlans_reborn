# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A UI Renderer or old Burn In node in a graph preset (#759): Unreal draws it into the picture of the other renderer and
writes no file for it, so it is no layer of its own, unless its "Composite Onto Final Image" is switched off. The prep
script runs against the stub ``unreal`` module.
"""
import pytest

from tests.unit.worker.unreal import _ue_stub as ue
from tests.unit.worker.unreal._executor_fakes import params
from tests.unit.worker.unreal.ue_scripts._discovery import run_list
from tests.unit.worker.unreal.ue_scripts.test_range_prep import CUTS, run as run_prep

OFF = {'override_composite_onto_final_image': True, 'composite_onto_final_image': False}
UI, BURN_IN = ue.MovieGraphUIRendererNode, ue.MovieGraphBurnInNode


def preset(*extra, on_globals=(), renderers=1, **outputs):
    """One layer with ``renderers`` ordinary renderers and the nodes ``extra``; ``outputs``: more outputs."""
    passes = [ue.MovieGraphDeferredRenderPassNode() for _ in range(renderers)]
    return ue.MovieGraphConfig({
        'Globals': [ue.MovieGraphGlobalOutputSettingNode(), ue.MovieGraphImageSequenceOutputNode_PNG(), *on_globals],
        'layer': [ue.MovieGraphRenderLayerNode(), *extra, *passes], **outputs})


def pinned():
    """The value comes in through a pin: the farm cannot know it."""
    node = UI()
    node.pins = {'bCompositeOntoFinalImage': None}
    return node


@pytest.mark.parametrize('graph', [
    lambda: preset(UI()),
    lambda: preset(BURN_IN()),
    lambda: preset(UI(composite_onto_final_image=False)),
    lambda: preset(UI(**OFF, disabled=True)),
], ids=['ui', 'burn-in', 'off-without-its-override', 'disabled'])
def test_a_node_drawn_into_the_picture_is_no_layer(tmp_path, monkeypatch, graph):
    """#759: the preset renders one picture, so the farm makes its queue."""
    result, error, _world = run_prep(tmp_path, monkeypatch, graph(), params(frame=50))
    assert error is None and result['ok'] is True, result


@pytest.mark.parametrize('graph,layers', [
    (lambda: preset(UI(**OFF)), 2),
    (lambda: preset(UI(), on_globals=[UI(**OFF)]), 2),
    (lambda: preset(pinned()), 2),
    (lambda: preset(UI(), BURN_IN()), 3),
    (lambda: preset(UI(), renderers=2), 2),
    (lambda: preset(second=[ue.MovieGraphRenderLayerNode(), UI()]), 2),
], ids=['own-picture', 'own-picture-by-globals', 'value-from-a-pin', 'both-kinds', 'two-renderers', 'ui-in-its-own-layer'])
def test_what_may_write_another_picture_stays_refused(tmp_path, monkeypatch, graph, layers):
    """#759: a second picture, or a value the farm cannot be sure of, is refused before anything renders."""
    result, error, _world = run_prep(tmp_path, monkeypatch, graph(), params(frame=50))
    assert error is not None and result['kind'] == 'project' and 'queue_asset' not in result
    assert result['error'] == f'Preset renders {layers} layers; phase 1 supports one.'


def test_a_missing_property_is_named(tmp_path, monkeypatch):
    """#759: an Unreal without the property fails the prep with its name; the node is not guessed to be drawn."""
    node = UI()
    del node.props['override_composite_onto_final_image']
    result, error, _world = run_prep(tmp_path, monkeypatch, preset(node), params(frame=50))
    assert error is not None and 'queue_asset' not in result
    assert 'composite_onto_final_image' in result['error'] and 'MovieGraphUIRendererNode' in result['error']


def test_discovery_reports_one_layer(tmp_path, monkeypatch):
    """#759: the shot list says that the preset's layers fit; it uses the same count."""
    result, error, _world = run_list(tmp_path, monkeypatch, preset(UI()), ue.Sequence(0, 1000, [CUTS]))
    assert error is None and result['preset_facts']['layers_ok'] is True, result

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A graph preset waits for materials that Unreal still prepares (#808): the prep switches "Flush Asset Compiler" and
"Flush Shader Compiler" on in the farm's copy, only where the preset leaves them unset, and logs what the copy has.
"""
import pytest

from tests.unit.worker.unreal import _ue_stub as ue
from tests.unit.worker.unreal.test_ue_scripts import PRESET, poc_assets, run

ASSETS, SHADERS = NAMES = ('flush_asset_compiler', 'flush_shader_compiler')
FARM = 'True (set by the farm)'
Node = ue.MovieGraphGlobalGameOverridesNode


def prepared(tmp_path, monkeypatch, *nodes, mode='prepare'):
    """``(the copy's nodes as (override flag, value) per setting, what the log says per setting)``."""
    before = [dict(node.props) for node in nodes]
    result, error, world = run(tmp_path, monkeypatch, poc_assets(overrides=nodes), mode=mode)
    assert error is None and result['ok'] is True and result['warnings'] == []
    assert [node.props for node in nodes] == before and world['assets'][PRESET].branches['Globals'][1:] == list(nodes)
    dup = world['assets']['/Game/_SethlansFarm/Job42/MRG_Job42_0']
    copies = dup.get_nodes_for_branch(Node, 'Globals', False)
    said = [line.split(': ', 1)[1] for name in NAMES for line in world['logs'] if line.startswith(f'[SethlansPrep] {name}: ')]
    return [[(n.props.get('override_' + name), n.props.get(name)) for name in NAMES] for n in copies], said


ON, UNSET = (True, True), (False, False)


@pytest.mark.parametrize('mode', ['prepare', 'prepare_pilot'])
def test_what_the_preset_leaves_unset_is_switched_on(tmp_path, monkeypatch, mode):
    """#808: in the farm's copy only; the preset is never written. A memory test renders with the same settings."""
    assert prepared(tmp_path, monkeypatch, Node(), mode=mode) == ([[ON, ON]], [FARM, FARM])


def test_a_value_without_its_override_flag_is_unset(tmp_path, monkeypatch):
    """#808: Unreal does not use such a value."""
    assert prepared(tmp_path, monkeypatch, Node(**{SHADERS: True})) == ([[ON, ON]], [FARM, FARM])


@pytest.mark.parametrize('value', [False, True])
def test_a_setting_of_the_preset_is_respected(tmp_path, monkeypatch, value):
    """#808: each setting by itself; one node that sets it is enough, on whichever node Unreal asks first."""
    first, second = Node(), Node(**{'override_' + ASSETS: True, ASSETS: value})
    nodes, said = prepared(tmp_path, monkeypatch, first, second)
    assert nodes == [[UNSET, ON], [(True, value), ON]] and said == [f"{value} (the preset's own)", FARM]


def test_a_disabled_node_sets_nothing_and_is_not_changed(tmp_path, monkeypatch):
    """#808: Unreal skips it, so the setting counts as unset."""
    off = Node(disabled=True, **{'override_' + ASSETS: True, ASSETS: False})
    assert prepared(tmp_path, monkeypatch, off, Node()) == ([[(True, False), UNSET], [ON, ON]], [FARM, FARM])


def test_a_setting_shown_as_a_pin_is_left_alone(tmp_path, monkeypatch):
    """#808: what is wired to the pin decides."""
    node = Node()
    node.pins = {'bFlushAssetCompiler': None}
    nodes, said = prepared(tmp_path, monkeypatch, node)
    assert nodes == [[UNSET, ON]] and said == ['a pin of the preset, left as it is', FARM]


@pytest.mark.parametrize('nodes', [(), (Node(disabled=True),)], ids=['none', 'disabled'])
def test_without_a_node_the_job_goes_on_and_the_log_says_so(tmp_path, monkeypatch, nodes):
    """#808."""
    copies, said = prepared(tmp_path, monkeypatch, *nodes)
    assert copies == [[UNSET, UNSET]] * len(nodes)
    assert said == ['not set, the preset has no enabled Global Game Overrides node'] * 2


def test_a_name_unreal_does_not_have_never_ends_the_job(tmp_path, monkeypatch):
    """#808: the render goes on as before, the other setting is still made, and the log names what is missing."""
    monkeypatch.setattr(Node, 'DEFAULTS', {k: v for k, v in Node.DEFAULTS.items() if ASSETS not in k})
    nodes, said = prepared(tmp_path, monkeypatch, Node())
    assert nodes == [[(None, None), ON]] and said == ['not set (AttributeError); the render goes on without it', FARM]

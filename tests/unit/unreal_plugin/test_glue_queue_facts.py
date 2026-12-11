# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The queue's jobs read as ``JobFacts`` (UP-SND-5, UP-PF-1)."""
import importlib

import pytest

from tests.unit.unreal_plugin._glue_stub import AudioNode, Graph, Job, Named, Node


def _read(ue, *jobs):
    ue.state.jobs = list(jobs)
    return importlib.import_module("sethlans_unreal.glue.queue_facts").read()


@pytest.mark.parametrize("mode, graph, origin, expected", [
    ("GRAPH", Graph("/Game/G.G"), None, ("graph", "/Game/G.G")),
    ("PRESET", None, Named("/Game/P.P"), ("preset", "/Game/P.P")),
    ("PRESET", None, None, ("preset", None)),
    ("BASIC", None, None, ("basic", None)),
    ("PRESET", Graph("/Game/Old.Old"), Named("/Game/P.P"), ("preset", "/Game/P.P")),  # switched back from graph
    ("PRESET", Graph("/Game/Old.Old"), None, ("preset", None)),
    ("GRAPH", Graph("/Game/G.G"), Named("/Game/P.P"), ("graph", "/Game/G.G")),  # the origin is not read
    ("BASIC", Graph("/Game/G.G"), Named("/Game/P.P"), ("basic", None)),
    ("GRAPH", None, None, ("graph", None)),
    ("PRESET", None, Named("/Engine/Transient.X"), ("preset", None)),
    ("PRESET", None, Named("/Temp/Untitled_1.Untitled_1"), ("preset", None)),
    ("GRAPH", Graph("/Engine/Transient/G.G"), None, ("graph", None)),
])
def test_the_mode_decides_which_pointer_is_the_preset_path(ue, plugin, mode, graph, origin, expected):
    """UP-SND-5: graph reads the graph pointer, preset the origin, basic none, never the other pointer; an asset in
    an unsaved package (Transient, Temp) gives None."""
    [facts] = _read(ue, Job(mode=mode, graph=graph, origin=origin))
    assert (facts.config_mode, facts.preset_path) == expected


@pytest.mark.parametrize("text, expected", [
    ("/Game/M.M", "/Game/M.M"), ("None", ""), ("", ""), ("/Temp/Untitled_1.Untitled_1", ""),
    ("/Engine/Transient.M", ""),
])
def test_a_null_or_unsaved_map_or_sequence_is_empty(ue, plugin, text, expected):
    """UP-SND-5: the text "None" (a null soft path) and a path in an unsaved package become "", so a job with no
    map gives E4, not E5."""
    [facts] = _read(ue, Job(map_text=text, sequence_text=text, mode="BASIC"))
    assert (facts.map_path, facts.sequence_path) == (expected, expected)


def test_the_jobs_come_in_queue_order_with_name_and_enabled_state(ue, plugin):
    """UP-PF-1: index from 0, name and enabled state."""
    facts = _read(ue, Job(name="A", enabled=False, mode="BASIC"), Job(name="B", mode="BASIC"))
    assert [(f.index, f.name, f.enabled) for f in facts] == [(0, "A", False), (1, "B", True)]


def test_an_unknown_config_mode_raises(ue, plugin):
    """UP-SND-5: an unknown mode must not get the Basic text."""
    with pytest.raises(ValueError, match="config mode"):
        _read(ue, Job(mode="SOMETHING_NEW"))


@pytest.mark.parametrize("graph, expected", [
    (Graph(branches={"Globals": [Node(), AudioNode()]}), True),
    (Graph(branches={"Globals": [Node()], "Other": [AudioNode()]}), True),
    (Graph(branches={"Globals": [Node()], "Other": []}), False),
    (None, False),
])
def test_a_graph_has_audio_when_any_branch_has_an_audio_output_node(ue, plugin, graph, expected):
    """UP-PF-1: the worker's rule exactly: the node in Globals, in another branch, or none; a None graph has no
    sound."""
    [facts] = _read(ue, Job(mode="GRAPH", graph=graph))
    assert facts.has_audio_output is expected


@pytest.mark.parametrize("mode, expected", [("PRESET", True), ("BASIC", False)])
def test_preset_jobs_have_sound_and_basic_jobs_do_not(ue, plugin, mode, expected):
    """UP-PF-1: preset jobs always count as having sound; basic jobs none."""
    [facts] = _read(ue, Job(mode=mode, graph=Graph()))
    assert facts.has_audio_output is expected

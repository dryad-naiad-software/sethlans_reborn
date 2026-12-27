# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The jobs of the editor's Movie Render Queue as ``JobFacts`` (UP-PF-1, UP-SND-5)."""
import unreal

from ..core.facts import SUBGRAPHS, JobFacts

UNSAVED_PREFIXES = ("/Engine/Transient.", "/Engine/Transient/", "/Temp/")  # packages that are not saved


def _saved(path):
    return not path.startswith(UNSAVED_PREFIXES)


def _soft_path(soft):
    """The text of a soft object path; ``""`` for a null path (the text ``"None"``) or an unsaved package."""
    text = soft.export_text()
    return text if text not in ("", "None") and _saved(text) else ""


def _asset_path(asset):
    """The asset's path, or ``None`` for no asset or one in an unsaved package."""
    if asset is None:
        return None
    path = asset.get_path_name()
    return path if _saved(path) else None


def _has_audio(graph):
    """The worker's rule exactly: any audio output node in any branch, disabled ones counted, no subgraph walk.

    Unreal does not list a node that only a later input of a Branch or Select node reaches; the farm refuses such a
    graph (``_graph_problem``), so the answer does not matter there."""
    if graph is None:
        return False
    for branch in graph.get_branch_names():
        for node in graph.get_nodes_for_branch(unreal.MovieGraphNode, branch, False):
            if isinstance(node, unreal.MovieGraphAudioOutputNode):
                return True
    return False


def _graph_problem(graph):
    """``JobFacts.graph_problem``: the worker's rule exactly (``preset_kind`` and ``refuse_switch_nodes`` in
    ``sethlans_prepare_queue.py``): subgraphs first, then the switch nodes on any output, disabled ones counted (#745)."""
    if graph is None:
        return ""
    if graph.get_all_contained_subgraphs():
        return SUBGRAPHS
    kinds = (("Branch", unreal.MovieGraphBranchNode), ("Select", unreal.MovieGraphSelectNode))
    branches = graph.get_branch_names()
    return ", ".join(name for name, cls in kinds
                     if any(graph.get_nodes_for_branch(cls, branch, False) for branch in branches))


def _mode_facts(job):
    """``(config_mode, preset_path, has_audio_output, graph_problem)``; only the pointer of the job's own mode is read."""
    mode = job.get_config_mode()
    if mode == unreal.MoviePipelineConfigMode.GRAPH:
        graph = job.get_graph_preset()
        return "graph", _asset_path(graph), _has_audio(graph), _graph_problem(graph)
    if mode == unreal.MoviePipelineConfigMode.PRESET:
        return "preset", _asset_path(job.get_preset_origin()), True, ""
    if mode == unreal.MoviePipelineConfigMode.BASIC:
        return "basic", None, False, ""
    raise ValueError(f"unknown Movie Render Queue config mode: {mode!r}")


def read():
    """One ``JobFacts`` per queue job, in queue order.  An exception from ``unreal`` propagates."""
    queue = unreal.get_editor_subsystem(unreal.MoviePipelineQueueSubsystem).get_queue()
    found = []
    for index, job in enumerate(queue.get_jobs()):
        mode, preset_path, audio, problem = _mode_facts(job)
        found.append(JobFacts(index, job.job_name, job.is_enabled(), _soft_path(job.map), _soft_path(job.sequence),
                              mode, preset_path, audio, problem))
    return tuple(found)

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A stub ``unreal`` module for the plugin's glue, built only from names on ``ue_api_names.json`` (the worker's
``_ue_stub*.py`` do the same for the scripts).  ``make_unreal`` returns the module; its ``state`` holds what the
glue reads and what it did.  Not a test module.

The graphs are the worker's stub graphs, whose ``get_nodes_for_branch`` misses nodes as Unreal's does (#743)."""
import os
import types

from tests.unit.worker.unreal._ue_stub_graph import MovieGraphBranchNode, MovieGraphConfig, MovieGraphSelectNode
from tests.unit.worker.unreal._ue_stub_mrq import MovieGraphNode as Node


class Named:
    """Anything with ``get_name`` or ``get_path_name`` (a package, an asset)."""

    def __init__(self, text):
        self.text = text

    def get_name(self):
        return self.text

    def get_path_name(self):
        return self.text


class Soft:
    """A soft object path."""

    def __init__(self, text):
        self.text = text

    def export_text(self):
        return self.text


class AudioNode(Node):
    """``MovieGraphAudioOutputNode``."""


class Graph(Named, MovieGraphConfig):
    """A graph asset at ``path``: ``branches`` maps an output's name to its chain of nodes (disabled ones included)."""

    def __init__(self, path="/Game/G.G", branches=None, subgraphs=()):
        Named.__init__(self, path)
        MovieGraphConfig.__init__(self, branches or {"Globals": []}, subgraphs)


class Job:
    """A queue job; both asset pointers are independent, as in the engine."""

    def __init__(self, name="Cine", enabled=True, map_text="/Game/M.M", sequence_text="/Game/S.S", mode="graph",
                 graph=None, origin=None):
        self.job_name, self.map, self.sequence = name, Soft(map_text), Soft(sequence_text)
        self._enabled, self._mode, self._graph, self._origin = enabled, mode, graph, origin

    def is_enabled(self):
        return self._enabled

    def get_config_mode(self):
        return self._mode

    def get_graph_preset(self):
        return self._graph

    def get_preset_origin(self):
        return self._origin


class Queue:
    def __init__(self, jobs):
        self.jobs = jobs

    def get_jobs(self):
        return list(self.jobs)


class QueueSubsystem:
    """``MoviePipelineQueueSubsystem``."""

    def __init__(self, state):
        self.state = state

    def get_queue(self):
        return Queue(self.state.jobs)


class State:
    """What the glue reads (set by a test) and what it did."""

    def __init__(self):
        self.command_line = "-log"
        self.project_file = ""
        self.engine_version = "5.8.4-58902052+++UE5+Release-5.8"
        self.dirty_content, self.dirty_maps = [], []
        self.jobs = []
        self.stamp = "dev"
        self.logs, self.registered, self.unregistered = [], [], []


def make_unreal(state):
    """The stub module for ``state``."""
    module = types.ModuleType("unreal")
    mode = types.SimpleNamespace(GRAPH="GRAPH", PRESET="PRESET", BASIC="BASIC")
    module.MoviePipelineConfigMode = mode
    module.SystemLibrary = types.SimpleNamespace(get_command_line=lambda: state.command_line,
                                                 get_engine_version=lambda: state.engine_version)
    module.Paths = types.SimpleNamespace(
        get_project_file_path=lambda: state.project_file,
        convert_relative_path_to_full=lambda path: os.path.join(os.path.dirname(os.path.abspath(__file__)), path))
    module.EditorLoadingAndSavingUtils = types.SimpleNamespace(
        get_dirty_content_packages=lambda: [Named(n) for n in state.dirty_content],
        get_dirty_map_packages=lambda: [Named(n) for n in state.dirty_maps])
    module.MoviePipelineQueueSubsystem = QueueSubsystem
    module.get_editor_subsystem = lambda cls: cls(state)
    module.MovieGraphNode, module.MovieGraphAudioOutputNode = Node, AudioNode
    module.MovieGraphBranchNode, module.MovieGraphSelectNode = MovieGraphBranchNode, MovieGraphSelectNode
    module.log = lambda text: state.logs.append(("log", text))
    module.log_warning = lambda text: state.logs.append(("warning", text))
    module.log_error = lambda text: state.logs.append(("error", text))
    module.register_slate_post_tick_callback = lambda func: (state.registered.append(func), "handle")[1]
    module.unregister_slate_post_tick_callback = lambda handle: state.unregistered.append(handle)
    module.SethlansUnrealBuildInfo = types.SimpleNamespace(get_build_stamp=lambda: state.stamp)
    return module

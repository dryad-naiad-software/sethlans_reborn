# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Fill the plugin's throwaway test project by script, inside Unreal 5.8 (the PythonScript commandlet, no render)::

    UnrealEditor-Cmd <project>.uproject -run=pythonscript -script=<this file> -unattended -nosplash -nullrhi
        (plus the per-user profile redirect, a private Zen and local cache path and ``-notraceserver``, as the
        worker's farm launches use)

with ``SETHLANS_UNREAL_FIXTURE_PARAMS`` naming a JSON file ``{"report_path": "...", "content_root": "/Game/..."}``
(``content_root`` defaults to ``/Game/SethlansFixture``). The empty project comes from ``make_uproject.py``.
The Sethlans plugin must already be in the project's ``Plugins/`` folder, because it turns Movie Render Queue on
(``MovieRenderPipeline`` is off by default in UE 5.8); without it ``MoviePipelinePrimaryConfig`` and
``MovieGraphConfig`` do not exist.

It writes and saves, under the content root:

- ``Fixture_Map`` (a new blank level) and ``Fixture_Seq`` (a Level Sequence, 24 fps, frames 0-47, one camera cut over them);
- ``Fixture_Preset``: a saved legacy preset (``MoviePipelinePrimaryConfig``: deferred pass, PNG, output setting);
- ``Fixture_Graph_Audio`` and ``Fixture_Graph_NoAudio``: graphs (``MovieGraphConfig``) from the project's default
  graph with a PNG output, one with and one without an audio output node (the worker's rule, UP-PF-1); the audio
  node goes in the ``Globals`` branch (UE 5.8.4 allows it only there);
- ``Fixture_Queue`` with the seven jobs the plugin must classify (UP-SND-5, UP-PF-E4, UP-PF-E15): ``Graph``,
  ``GraphNoAudio``, ``Preset``, ``Basic``, ``GraphThenPreset`` (switched from Graph back to Preset; keeps its old
  graph), ``GraphThenPresetMode`` (switched to Preset with the mode buttons only: no preset origin, keeps its
  old graph) and ``PresetChanged`` (settings changed after picking the preset, as the queue editor does through
  ``SetConfiguration``, so its preset origin is null).

It refuses to run in any project but the throwaway one made by ``make_uproject.py`` (``refuse_reason``).

The report is always written: ``ok``, ``errors`` (one per failed step, never hidden), the graphs' nodes per branch
and each job's read-back facts. Then any failure raises, so the commandlet exits non-zero; callers judge by the
report, since the commandlet also exits non-zero when anything logs a Python error.
"""

import json
import os
import re

import unreal

PARAMS_ENV = "SETHLANS_UNREAL_FIXTURE_PARAMS"
DEFAULT_ROOT = "/Game/SethlansFixture"
GLOBALS_BRANCH = "Globals"
FIXTURE_DESCRIPTION = "Sethlans plugin test project (throwaway)"
CONTENT_ROOT_RE = re.compile(r"^/Game/[A-Za-z][A-Za-z0-9_]{0,39}$")
R = {"ok": False, "errors": [], "assets": {}, "graphs": {}, "jobs": {}}


class FixtureError(RuntimeError):
    """A fixture step failed; the message says which."""


def asset_tools():
    return unreal.AssetToolsHelpers.get_asset_tools()


def save(asset):
    if not unreal.EditorAssetLibrary.save_loaded_asset(asset, False):
        raise FixtureError(f"could not save {asset.get_path_name()}")
    return asset.get_path_name()


def create(name, root, cls, factory):
    asset = asset_tools().create_asset(name, root, cls, factory)
    if asset is None:
        raise FixtureError(f"create_asset returned None for {root}/{name}")
    return asset


def make_map(root):
    path = f"{root}/Fixture_Map"
    if not unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).new_level(path):
        raise FixtureError(f"LevelEditorSubsystem.new_level({path}) returned False")
    return f"{path}.Fixture_Map"


def make_sequence(root):
    seq = create("Fixture_Seq", root, unreal.LevelSequence, unreal.LevelSequenceFactoryNew())
    seq.set_display_rate(unreal.FrameRate(24, 1))
    seq.set_playback_start(0)
    seq.set_playback_end(48)
    track = seq.add_track(unreal.MovieSceneCameraCutTrack)  # the worker's prep needs one camera cut over the range
    if track is None:
        raise FixtureError("Fixture_Seq: could not add a camera cut track")
    section = track.add_section()
    if section is None:
        raise FixtureError("Fixture_Seq: could not add a camera cut section")
    section.set_range(0, 48)
    read = (section.get_start_frame(), section.get_end_frame(), section.is_active())
    if read != (0, 48, True):
        raise FixtureError(f"Fixture_Seq: camera cut reads {read}, wanted (0, 48, True)")
    return save(seq)


def make_preset(root):
    preset = create("Fixture_Preset", root, unreal.MoviePipelinePrimaryConfig,
                    unreal.MoviePipelinePrimaryConfigFactory())
    for cls in (unreal.MoviePipelineDeferredPassBase, unreal.MoviePipelineImageSequenceOutput_PNG,
                unreal.MoviePipelineOutputSetting):
        if preset.find_or_add_setting_by_class(cls) is None:
            raise FixtureError(f"preset: could not add {cls.__name__}")
    save(preset)
    return preset


def graph_nodes(graph):
    """Nodes per branch, by the worker's rule: ``get_nodes_for_branch(MovieGraphNode, branch, False)``."""
    return {str(b): graph.get_nodes_for_branch(unreal.MovieGraphNode, b, False) for b in graph.get_branch_names()}


def has_node(graph, cls):
    return any(isinstance(n, cls) for nodes in graph_nodes(graph).values() for n in nodes)


def output_branch(graph):
    """The branch that already holds a file output node (the default graph's), else the first branch."""
    per_branch = graph_nodes(graph)
    for branch, nodes in per_branch.items():
        if any(isinstance(n, unreal.MovieGraphFileOutputNode) for n in nodes):
            return branch
    if not per_branch:
        raise FixtureError("graph has no branches")
    return next(iter(per_branch))


def add_node(graph, cls, branch):
    if graph.insert_before(graph.get_output_node(), cls, branch) is None:
        raise FixtureError(f"insert_before({cls.__name__}, {branch}) returned None")


def make_graph(root, name, with_audio):
    graph = create(name, root, unreal.MovieGraphConfig, unreal.MovieGraphConfigFactory())
    if has_node(graph, unreal.MovieGraphAudioOutputNode):
        raise FixtureError(f"{name}: the project's default graph already has an audio output node")
    branch = output_branch(graph)
    add_node(graph, unreal.MovieGraphImageSequenceOutputNode_PNG, branch)
    if with_audio:
        if GLOBALS_BRANCH not in [str(b) for b in graph.get_branch_names()]:
            raise FixtureError(f"{name}: the graph has no Globals branch")
        # Audio output is restricted to Globals in UE 5.8.4 (UMovieGraphAudioOutputNode::GetBranchRestriction).
        add_node(graph, unreal.MovieGraphAudioOutputNode, GLOBALS_BRANCH)
    if has_node(graph, unreal.MovieGraphAudioOutputNode) != with_audio:
        raise FixtureError(f"{name}: audio output node check failed after the edit")
    if not has_node(graph, unreal.MovieGraphImageSequenceOutputNode_PNG):
        raise FixtureError(f"{name}: PNG output node not reachable after the edit")
    R["graphs"][name] = {b: [type(n).__name__ for n in nodes] for b, nodes in graph_nodes(graph).items()}
    save(graph)
    return graph


def new_job(queue, name, map_path, seq_path):
    job = queue.allocate_new_job(unreal.MoviePipelineExecutorJob)
    job.job_name = name
    job.map = unreal.SoftObjectPath(map_path)
    job.sequence = unreal.SoftObjectPath(seq_path)
    return job


def change_after_pick(job, preset):
    """Pick the preset, then change a setting the way the queue editor does (``SetConfiguration``)."""
    job.set_preset_origin(preset)
    edited = unreal.new_object(unreal.MoviePipelinePrimaryConfig)
    edited.copy_from(job.get_configuration())
    edited.find_or_add_setting_by_class(unreal.MoviePipelineOutputSetting).set_editor_property(
        "zero_pad_frame_numbers", 6)
    job.set_configuration(edited)


def set_basic(job):
    if not job.set_config_mode(unreal.MoviePipelineConfigMode.BASIC):
        raise FixtureError("set_config_mode(BASIC) returned False")


def switch_mode_only(job, graph):
    """The editor's mode buttons: a Graph job to Preset with ``SetConfigMode`` only (origin stays null)."""
    job.set_graph_preset(graph)
    if not job.set_config_mode(unreal.MoviePipelineConfigMode.PRESET):
        raise FixtureError("GraphThenPresetMode: set_config_mode(PRESET) returned False")


def fill_queue(queue, paths, preset, graphs):
    """Add the seven jobs; returns {job name: (expected mode, expected graph, expected origin)}."""
    audio, silent = graphs
    steps = {
        "Graph": (lambda j: j.set_graph_preset(audio), ("GRAPH", audio, None)),
        "GraphNoAudio": (lambda j: j.set_graph_preset(silent), ("GRAPH", silent, None)),
        "Preset": (lambda j: j.set_preset_origin(preset), ("PRESET", None, preset)),
        "Basic": (set_basic, ("BASIC", None, None)),
        "GraphThenPreset": (lambda j: (j.set_graph_preset(silent), j.set_preset_origin(preset)),
                            ("PRESET", silent, preset)),
        "GraphThenPresetMode": (lambda j: switch_mode_only(j, silent), ("PRESET", silent, None)),
        "PresetChanged": (lambda j: change_after_pick(j, preset), ("PRESET", None, None)),
    }
    expected = {}
    for name, (configure, want) in steps.items():
        configure(new_job(queue, name, *paths))
        expected[name] = want
    return expected


def path_of(obj):
    return obj.get_path_name() if obj is not None else None


def check_jobs(queue, expected):
    names = {job.job_name for job in queue.get_jobs()}
    if names != set(expected):
        raise FixtureError(f"job names differ: missing {sorted(set(expected) - names)}, "
                           f"extra {sorted(names - set(expected))}")
    problems = []
    for job in queue.get_jobs():
        mode, graph, origin = job.get_config_mode(), job.get_graph_preset(), job.get_preset_origin()
        got = {"mode": getattr(mode, "name", repr(mode)), "graph": path_of(graph), "origin": path_of(origin)}
        R["jobs"][job.job_name] = got
        want_mode, want_graph, want_origin = expected[job.job_name]
        want = {"mode": want_mode, "graph": path_of(want_graph), "origin": path_of(want_origin)}
        if got != want:
            problems.append(f"{job.job_name}: got {got}, want {want}")
    if problems:
        raise FixtureError("; ".join(problems))


def make_queue(root, paths, preset, graphs):
    queue = create("Fixture_Queue", root, unreal.MoviePipelineQueue, None)
    expected = fill_queue(queue, paths, preset, graphs)
    save(queue)
    check_jobs(queue, expected)
    return queue.get_path_name()


def step(name, func, *args):
    try:
        return func(*args)
    except Exception as exc:  # every failure is reported, then raised at the end
        R["errors"].append(f"{name}: {type(exc).__name__}: {str(exc)[:300]}")
        return None


def build(root):
    if unreal.EditorAssetLibrary.does_directory_exist(root) and unreal.EditorAssetLibrary.list_assets(root, True, False):
        raise FixtureError(f"{root} already holds assets; the fixture goes into a new project")
    map_path = step("map", make_map, root)
    seq_path = step("sequence", make_sequence, root)
    preset = step("preset", make_preset, root)
    graphs = (step("graph with audio", make_graph, root, "Fixture_Graph_Audio", True),
              step("graph without audio", make_graph, root, "Fixture_Graph_NoAudio", False))
    R["assets"] = {"map": map_path, "sequence": seq_path, "preset": path_of(preset),
                   "graphs": [path_of(g) for g in graphs]}
    if None in (map_path, seq_path, preset) or None in graphs:
        raise FixtureError("an asset step failed; the queue is not made")
    R["assets"]["queue"] = step("queue", make_queue, root, (map_path, seq_path), preset, graphs)


def refuse_reason(uproject_path, root):
    """Why this is not the throwaway project (or content root), or an empty string."""
    if not CONTENT_ROOT_RE.fullmatch(root):
        return f"content root {root!r} does not match {CONTENT_ROOT_RE.pattern}"
    if any(part.lower() == "unreal projects" for part in re.split(r"[\\/]", uproject_path)):
        return f"{uproject_path} lies in an 'Unreal Projects' folder"
    try:
        with open(uproject_path, encoding="utf-8") as fh:
            body = json.load(fh)
    except (OSError, ValueError) as exc:
        return f"cannot read {uproject_path} as JSON: {exc}"
    if not isinstance(body, dict) or body.get("Description") != FIXTURE_DESCRIPTION:
        return f"{uproject_path} is not the throwaway test project (Description differs)"
    if "Modules" in body or "Plugins" in body:
        return f"{uproject_path} has a Modules or Plugins key; it is not the empty throwaway project"
    return ""


def main():
    with open(os.environ[PARAMS_ENV], encoding="utf-8") as fh:
        params = json.load(fh)
    root = params.get("content_root") or DEFAULT_ROOT
    reason = refuse_reason(unreal.Paths.get_project_file_path(), root)
    if reason:
        R["errors"].append(f"refused: {reason}")
        with open(params["report_path"], "w", encoding="utf-8") as fh:
            json.dump(R, fh, indent=1)
        raise FixtureError(reason)
    try:
        build(root)
    except Exception as exc:
        R["errors"].append(f"build: {type(exc).__name__}: {str(exc)[:300]}")
    R["ok"] = not R["errors"]
    with open(params["report_path"], "w", encoding="utf-8") as fh:
        json.dump(R, fh, indent=1)
    if not R["ok"]:
        raise FixtureError(f"fixture failed: {R['errors']}")
    unreal.log("SETHLANS_FIXTURE ok")


main()  # the PythonScript commandlet runs the file; it is never imported

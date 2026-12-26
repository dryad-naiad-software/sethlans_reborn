# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The farm's copies of a preset: one per queue job (FR-SW-3, FR-SA-2; split from the prep script for #732).

Runs in UE 5.8's embedded Python, loaded by the prep script from one fixed
file (``importlib.util.spec_from_file_location``, never through
``sys.path``). Data, not a worker module: it imports only ``unreal``.

``duplicate(eal, edit, kind, job, params, warnings)`` copies the
preset, sets the frame range and the output directory on the copy, calls
``edit`` on it (the edits module's changes, or the audio edits, with texture
streaming on top where the job asks for it), checks that the copy renders one
layer and saves it. The artist's preset is never changed.

``graph_layers`` and ``legacy_passes`` count what a preset or copy renders;
shot discovery uses them too.
"""
import unreal


class CopiesError(RuntimeError):
    """A copy that cannot be made; the text is composed here: safe to report. ``project`` (RT-12): the preset is
    the cause, so every machine would fail the same way."""

    def __init__(self, msg, project=False):
        super().__init__(msg)
        self.project = project


def all_nodes(graph, cls):
    out = []
    for branch in graph.get_branch_names():
        out += [n for n in graph.get_nodes_for_branch(cls, branch, False) if n not in out]
    return out


def graph_layers(graph):
    layers = 0
    for branch in graph.get_branch_names():
        rl = [n for n in graph.get_nodes_for_branch(unreal.MovieGraphRenderLayerNode, branch, False) if not n.is_disabled()]
        passes = [n for n in graph.get_nodes_for_branch(unreal.MovieGraphRenderPassNode, branch, False)
                  if not n.is_disabled()]
        if rl:
            layers += len(rl) * max(1, len(passes))  # each enabled layer writes one file per pass
    return layers


def legacy_passes(preset):
    return len([s for s in preset.get_all_settings() if isinstance(s, unreal.MoviePipelineRenderPass) and s.is_enabled()])


def override_graph(dup, start, end, params):
    gos = all_nodes(dup, unreal.MovieGraphGlobalOutputSettingNode)
    if not gos:
        raise CopiesError("Preset has no Global Output Settings node.", project=True)
    for node in gos:
        for edge, value in (("start", start), ("end", end)):
            bound = unreal.MovieGraphSequencePlaybackRangeBound()
            bound.type, bound.value = unreal.MovieGraphSequenceRangeType.CUSTOM, int(value)
            node.set_editor_property(f"override_custom_playback_range_{edge}", True)
            node.set_editor_property(f"custom_playback_range_{edge}", bound)
        node.set_editor_property("override_output_directory", True)
        node.set_editor_property("output_directory", unreal.DirectoryPath(path=params["output_dir"]))


def override_legacy(dup, start, end, params):
    out = dup.find_or_add_setting_by_class(unreal.MoviePipelineOutputSetting)
    out.set_editor_property("use_custom_playback_range", True)
    out.set_editor_property("custom_start_frame", int(start))
    out.set_editor_property("custom_end_frame", int(end))
    out.set_editor_property("output_directory", unreal.DirectoryPath(params["output_dir"]))
    out.set_editor_property("file_name_format", params["file_name_format"])


def duplicate(eal, edit, kind, job, params, warnings):
    """One farm copy for ``job`` ``(index, start, end)``, over ``[start, end)``: range and directory here, then ``edit``
    (FR-SW-3, FR-SA-2). Returns the copy and the facts ``edit`` reports."""
    index, start, end = job
    dup = eal.duplicate_asset(params["preset"], f"{params['package_root']}/MRG_Job{params['job_id']}_{index}")
    if dup is None:
        raise CopiesError("Could not duplicate the preset.")
    (override_graph if kind == "graph" else override_legacy)(dup, start, end, params)
    facts = edit(dup, kind, params, warnings)  # format (or sound), output settings, size, draft; never the original
    layers = graph_layers(dup) if kind == "graph" else legacy_passes(dup)
    if layers != 1 and (kind == "graph" or layers > 1):
        raise CopiesError(f"Preset renders {layers} layers; phase 1 supports one.", project=True)
    eal.save_loaded_asset(dup, False)
    return dup, facts

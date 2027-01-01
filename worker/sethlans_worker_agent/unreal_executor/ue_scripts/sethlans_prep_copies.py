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

``wait_until_ready`` lets a graph copy wait for what Unreal still prepares
(materials and other assets, #808) or still loads (levels, textures, grass,
#816), as a Movie Render Queue preset does. Every render of the farm goes
through ``duplicate``, so the memory test measures with the same settings.
It runs before ``edit``, which has the last word. A sound job's copy does not
wait for streamed data: that wait drops parts of a sound that still load
(#844), and the audio edits keep it off, also on a node added here.

``preset_kind`` tells a Movie Render Graph from a Movie Render Queue preset and
refuses one the farm cannot change safely (#743).

``graph_layers`` and ``legacy_passes`` count what a preset or copy renders;
shot discovery uses them too.
"""
import unreal

# The "Flush ..." settings of a graph, all off by default (MovieGraphGlobalGameOverrides.cpp:21-25), in the order Unreal
# asks them before every sample (MovieGraphDefaultRenderer.cpp:466-531).
# The two compiler ones only wait together: the shader one submits what is missing, the asset one waits for everything
# submitted (it runs first, so what is submitted now is waited for one step later).
# The other three (#816): Movie Render Queue always waits for levels, and for streamed data and grass unless its preset
# says otherwise (MoviePipelineRendering.cpp:641-677, MoviePipelineGameOverrideSetting.h:43-48).
# Grass: without the wait Unreal adds one patch per tick (LandscapeGrass.cpp:3129), so how much stands in a picture
# depends on how long that Unreal has run: pieces of a shot would differ, and a memory test of single frames would
# measure less grass than a long render has.
# Streamed data: this wait loads every texture detail the view wants, without the limit of the texture pool, and keeps
# what is loaded (StreamingManagerTexture.cpp:794-805). A render can need more graphics memory than without it.
WAITS = ("flush_level_streaming", "flush_asset_compiler", "flush_shader_compiler", "flush_streaming_managers",
         "flush_grass_streaming")
# Never for a sound job: the manager of the sound parts "waits" by cancelling its loads (AudioStreamingCache.cpp:489).
STREAMED = "flush_streaming_managers"


class CopiesError(RuntimeError):
    """A copy that cannot be made; the text is composed here: safe to report. ``project`` (RT-12): the preset is
    the cause, so every machine would fail the same way."""

    def __init__(self, msg, project=False):
        super().__init__(msg)
        self.project = project


# #743: ``get_nodes_for_branch`` stops listing once the first path through such a node reaches the graph's Inputs node.
# The remedy comes first: a memory test's reason is cut at 200 characters.
SWITCH_NODE = (
    "The preset has a Branch or Select node ({found}), which the farm cannot use yet. In Unreal, save a copy of the preset "
    "without any such node and send that copy. A disabled one counts too. Give the copy one render layer with one renderer "
    "and only the settings this render needs. The reason: such a node switches between several paths, and Sethlans can read "
    "and change the settings on the first path only, so the farm could render the wrong size, frames or files.")
SUBGRAPHS = (
    "The preset uses subgraphs, which the farm cannot use yet. In Unreal, save a copy of the preset without any subgraph "
    "node and send that copy. A disabled or unconnected one counts too.")


def refuse_switch_nodes(graph):
    """#743: a Branch or Select node on any output of the graph is refused. The first one on each output is always
    listed: the way from the Outputs node to it has no other path. A disabled one is refused too: Unreal then follows
    its first connected pin only, but when that path never reaches the Inputs node the other paths are listed as well."""
    kinds = (("Branch", unreal.MovieGraphBranchNode), ("Select", unreal.MovieGraphSelectNode))
    branches = graph.get_branch_names()
    found = [name for name, cls in kinds if any(graph.get_nodes_for_branch(cls, branch, False) for branch in branches)]
    if found:
        raise CopiesError(SWITCH_NODE.format(found=", ".join(found)), project=True)


def preset_kind(preset):
    """``graph`` or ``legacy``; a preset the farm cannot change safely fails here, before anything else reads it."""
    if isinstance(preset, unreal.MovieGraphConfig):
        if preset.get_all_contained_subgraphs():
            raise CopiesError(SUBGRAPHS, project=True)
        refuse_switch_nodes(preset)
        return "graph"
    if isinstance(preset, unreal.MoviePipelinePrimaryConfig):
        return "legacy"
    raise CopiesError(f"Preset class {preset.get_class().get_name()} is neither a Movie Render Graph nor an MRQ config.",
                      project=True)


def all_nodes(graph, cls):
    out = []
    for branch in graph.get_branch_names():
        out += [n for n in graph.get_nodes_for_branch(cls, branch, False) if n not in out]
    return out


def output_chains(graph):
    """The nodes of each output's own chain, in the graph's output order (#758). ``get_nodes_for_branch`` goes on into
    the outputs after it when a chain ends without a connection to the graph's Inputs node (``MovieGraphConfig.cpp:1542``),
    so its list is cut where the first node of a later output begins. An output that begins with the same node as an earlier
    one is listed from that one on, so "later" counts from there. Nodes that several outputs share stay in the chain of
    each: Unreal renders every output by itself."""
    listed = [list(graph.get_nodes_for_branch(unreal.MovieGraphNode, branch, False)) for branch in graph.get_branch_names()]
    firsts, chains = [nodes[0] for nodes in listed if nodes], []
    for nodes in listed:
        later = firsts[firsts.index(nodes[0]) + 1:] if nodes else []
        end = next((at for at, node in enumerate(nodes) if at and node in later), len(nodes))
        chains.append(nodes[:end])
    return chains


def _writes_own_picture(node):
    """Whether a UI Renderer or Burn In node may write a picture of its own ("Composite Onto Final Image" off).

    Unreal uses the value only with its override switched on, else the class default, which is on
    (``MovieGraphWidgetRendererBaseNode.h:28-33``). A value that comes in through a pin is not known here. The override's
    name keeps its second "b": Unreal takes only the leading one off ``bOverride_bComposite...``."""
    if _exposes(node, "composite_onto_final_image"):
        return True
    used = node.get_editor_property("override_b_composite_onto_final_image")
    value = node.get_editor_property("composite_onto_final_image")  # read in any case: a missing name must show
    return bool(used and not value)


def _pictures(passes, shared):
    """The renderers of one output that write a picture each; ``shared``: the enabled nodes on Globals (#759).

    Unreal draws a UI Renderer or Burn In node into the pictures of the same output's other renderers and writes no
    file for it, unless the node says otherwise (``MovieGraphImageSequenceOutputNode.cpp:272-279, 395-407``). It merges
    the nodes on Globals into the output, so a value there counts too (``MovieGraphConfig.cpp:2337-2365``). Counted as
    pictures all the same: without another renderer in the chain to draw onto; and nodes of both kinds together, because
    each takes the value of whichever comes first (``MovieGraphWidgetRendererBaseNode.cpp:128-138``); and where this Unreal
    lacks one of the names read here, which the log then says."""
    if len(passes) < 2:  # one renderer is one picture, whatever it is
        return passes
    try:
        widget = unreal.MovieGraphWidgetRendererBaseNode
        others = [n for n in passes if not isinstance(n, widget)]
        drawn = [n for n in passes + shared if isinstance(n, widget)]
        apart = len({type(n) for n in drawn}) > 1 or any(_writes_own_picture(n) for n in drawn)
    except Exception as exc:  # the preset is refused as one with several layers; the shot list still comes
        unreal.log(f"[SethlansPrep] every renderer counts as a picture, UI nodes could not be read: {exc}")
        return passes
    return passes if apart or not others else others


def graph_layers(graph):
    """How many layers the graph renders, over all its outputs. A node that only draws into another renderer's picture
    is no layer (``_pictures``).

    Known limits (#758), where Unreal renders more than this count says. (a) A later output starts at a node that also
    stands in the middle of an earlier output's chain: the lists of nodes look the same as for an earlier chain with an
    open end, so the earlier chain is cut there. (b) Unreal merges the nodes on Globals into every other output
    (``MovieGraphConfig.cpp:2298``); a layer or renderer there is counted for Globals only. The job then fails after the
    render: Unreal adds the layer, output or renderer name to the files, and the farm accepts exact names only (a single
    frame that one output alone writes is accepted, and right).
    Where Unreal renders less (#759): a layer whose only renderer is a UI Renderer or Burn In node, also when another node
    removes the real renderer beside it, is accepted and writes no picture; the job fails after the render."""
    layers = 0
    chains = [[n for n in chain if not n.is_disabled()] for chain in output_chains(graph)]
    shared = [n for name, chain in zip(graph.get_branch_names(), chains) if str(name) == "Globals" for n in chain]
    for enabled in chains:
        rl = [n for n in enabled if isinstance(n, unreal.MovieGraphRenderLayerNode)]
        passes = _pictures([n for n in enabled if isinstance(n, unreal.MovieGraphRenderPassNode)], shared)
        if rl:
            layers += len(rl) * max(1, len(passes))  # each enabled layer writes one file per picture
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


def _exposes(node, name):
    """Whether ``node`` shows ``name`` as a pin; Unreal's own name there is ``bFlushAssetCompiler``."""
    return any(str(info.name).lower() == "b" + name.replace("_", "") for info in node.get_exposed_properties())


def _add_overrides_node(dup):
    """A Global Game Overrides node on Globals, next to the Outputs node. The chain is read again: one that came apart
    would lose the output folder and the frame range too. The node overrides no other value, and Unreal uses the class
    defaults of its values for a graph without one, but for the game mode: any such node brings Movie Render Queue's own,
    a graph without one keeps the map's (MovieGraphGlobalGameOverrides.cpp:267-273). "None" here keeps the map's too."""
    before = list(dup.get_nodes_for_branch(unreal.MovieGraphNode, "Globals", False))
    node = dup.insert_before(dup.get_output_node(), unreal.MovieGraphGlobalGameOverridesNode, "Globals")
    if node is None or list(dup.get_nodes_for_branch(unreal.MovieGraphNode, "Globals", False)) != [node] + before:
        raise CopiesError("Could not add a Global Game Overrides node to the farm's copy of the preset.")
    node.set_editor_property("override_soft_game_mode_override", True)
    node.set_editor_property("soft_game_mode_override", None)
    if not node.get_editor_property("override_soft_game_mode_override") or node.get_editor_property("soft_game_mode_override"):
        raise CopiesError("Unreal did not keep the map's game mode on the farm's copy of the preset.")
    return node


def _wait(nodes, name, whose):
    """Switch ``name`` on where the preset leaves it unset; what the copy then has, read back."""
    if any(_exposes(node, name) for node in nodes):  # a value wired to the pin wins over the node's own
        return "a pin of the preset, left as it is"
    own = {bool(node.get_editor_property(name)) for node in nodes if node.get_editor_property("override_" + name)}
    if own:
        return f"{' and '.join(map(str, sorted(own)))} (the preset's own)"
    for node in nodes:
        node.set_editor_property("override_" + name, True)  # without it Unreal does not use the value
        node.set_editor_property(name, True)
        if not (node.get_editor_property("override_" + name) and node.get_editor_property(name)):
            raise CopiesError(f"Unreal did not keep {name} on the farm's copy of the preset.")
    return f"True ({whose})"


def wait_until_ready(dup, sound):
    """#808, #816: a graph renders what is ready, complete or not, unless ``WAITS`` are on. A preset that sets one, on or
    off, keeps it; one without an enabled Global Game Overrides node gets one in the farm's copy. ``sound``: ``STREAMED``
    is left to the audio edits, which switch it off and log it (#844)."""
    nodes = [n for n in all_nodes(dup, unreal.MovieGraphGlobalGameOverridesNode) if not n.is_disabled()]
    whose = "set by the farm"
    if not nodes:
        nodes, whose = [_add_overrides_node(dup)], "node added by the farm"
    for name in WAITS:
        if not (sound and name == STREAMED):
            unreal.log(f"[SethlansPrep] {name}: {_wait(nodes, name, whose)}")


def duplicate(eal, edit, kind, job, params, warnings):
    """One farm copy for ``job`` ``(index, start, end)``, over ``[start, end)``: range and directory here, then ``edit``
    (FR-SW-3, FR-SA-2). Returns the copy and the facts ``edit`` reports."""
    index, start, end = job
    dup = eal.duplicate_asset(params["preset"], f"{params['package_root']}/MRG_Job{params['job_id']}_{index}")
    if dup is None:
        raise CopiesError("Could not duplicate the preset.")
    (override_graph if kind == "graph" else override_legacy)(dup, start, end, params)
    if kind == "graph":
        wait_until_ready(dup, params["mode"] == "prepare_audio")
    facts = edit(dup, kind, params, warnings)  # format (or sound), output settings, size, draft; never the original
    layers = graph_layers(dup) if kind == "graph" else legacy_passes(dup)
    if layers != 1 and (kind == "graph" or layers > 1):
        raise CopiesError(f"Preset renders {layers} layers; phase 1 supports one.", project=True)
    eal.save_loaded_asset(dup, False)
    return dup, facts

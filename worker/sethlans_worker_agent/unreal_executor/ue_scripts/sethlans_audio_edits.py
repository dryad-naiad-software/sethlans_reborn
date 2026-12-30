# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Edits on an audio job's duplicate of a preset (sequence rendering FR-SA-2, U-4).

Runs in UE 5.8's embedded Python, loaded by the prep script from one fixed
file (``importlib.util.spec_from_file_location``, never through
``sys.path``) in mode ``prepare_audio``. Data, not a worker module: it
imports only ``unreal``, and uses the edits module's public helpers
(``sethlans_sequence_edits.py``, handed over by ``using(edits)``).

It edits **only the duplicate** the prep made; it never saves an asset, so
the artist's preset is never changed. ``apply(dup, kind, params, warnings,
edits)``, the research's audio-only recipe, after one check: a preset that
sets ``Sequencer.Audio.UsePlayUntilFinished`` or ``Sequencer.Audio.UseRepeating``
itself (console variable setting or Set Console Variable node) is refused, as
the sound export reads them before the render and cannot see that value.

1. **Outputs**: every image and video output is disabled and the sound
   output kept, writing the farm's file name format. Legacy: the wave output
   is added when missing (enabled), its own file name override cleared so the
   output setting's farm format applies. Graph: the preset's one audio output
   node (an enabled one preferred) is enabled; none, or more than one that
   could render, fails with fixed text.
2. **Output settings**, as on every farm duplicate.
3. **Size**: 128x72; the render pass is kept (MRG writes no ``.wav``
   without image data reaching its outputs).
4. **Temporal samples 2** (1 drifts about a frame per shot): legacy on the
   enabled anti-aliasing setting (added with the class defaults when
   missing); graph on every enabled sampling-method node (none fails).
5. **Camera cut warm-up off** (#731), on the same legacy setting: it plays
   the camera cut's frames before the shot without recording them, and a
   sound that goes on over the cut resumes where that left it, ahead of the
   picture, further at every cut. Off, the sequence waits at the shot's
   first frame during warm-up. A graph mixes no sound during warm-up, so
   warm-up does not make it drift.
6. **No frames after a shot** (#741), graphs only: for the path tracer's
   temporal denoiser a graph renders Frame Count extra frames at each shot's
   end and records sound during them, which makes every shot's sound too long.
   Frame Count is 0 on every path tracer node, overridden or not (the class
   default is 2); the pass stays on. A value wired to a Frame Count pin wins
   over the node's own (``UMovieGraphConfig::CopyOverriddenProperties``), so
   the copy's node stops exposing it first; one that still does fails.

7. **The whole sound** (#834), graphs only: the farm starts Unreal with the
   ``SOUND_START_CVAR`` that this job needs. A Set Console Variable node that
   sets it would win during the render (``FMovieGraphCVarManager::ApplyCVar``),
   so it is disabled on the copy.
8. **No flush of the streaming** (#844): it also throws away the parts of a sound
   that still wait to be loaded, and the sound is silent from there on. Movie
   Render Queue flushes in every picture unless Game Overrides say otherwise, a
   graph if its preset or the farm asks for it (``sethlans_prep_copies.WAITS``,
   #816; run before these edits). It is off on the copy; where that cannot be
   done the job goes on with a warning. The other waits stay: they load levels
   and grass and prepare assets, and cancel no load of a sound.

Everything else stays as the preset has it: engine and render warm-up
counts, a graph's motion-blur emulation, spatial samples. Property names are
U-4's to confirm on 5.8.4.
"""
import unreal

WIDTH, HEIGHT, TEMPORAL = 128, 72, 2
NO_AUDIO = "The preset has no audio output node; add one to render sound."
AUDIO_SEVERAL = "The preset has {n} audio output nodes that could render; keep exactly one enabled to render sound."
NO_SAMPLING = "The preset has no enabled sampling node to set 2 temporal samples; add one to render sound."
# The sound export reads these before the render and cannot see a value the preset sets (MovieSceneAudioSection.cpp).
SOUND_CVARS = ("Sequencer.Audio.UsePlayUntilFinished", "Sequencer.Audio.UseRepeating")
SETS_SOUND_CVAR = ("The preset sets {name}, which changes how sounds end and repeat; the sound job cannot see the "
                   "preset's value. Remove it from the preset to render sound.")
SOUND_START_CVAR = "MovieRenderPipeline.AudioLatencyCompensationFrames"
FRAME_COUNT_EXPOSED = ("The preset's path tracer still exposes Frame Count as a pin on the sound job's copy, so the sound "
                       "could be too long. Stop exposing it in the preset to render sound.")
FLUSH = "flush_streaming_managers"
NOT_FOR_SOUND = "False (a sound job never waits for it)"
FLUSHES = ("Sethlans could not switch off Flush Streaming Managers in its copy of the preset, so a sound may fall silent on "
           "a busy computer.")
CVAR_PRESETS = "The preset uses console variable presets; a sound setting they change is not detected."


class AudioEditsError(RuntimeError):
    """An edit that cannot be made; the text is fixed: safe to report. ``project`` (RT-12): the preset cannot be
    edited the same way on every machine."""
    project = True


def _audio_node(nodes):
    """The preset's one audio output node, an enabled one preferred; none, or several that could render, fail."""
    found = [n for n in nodes if isinstance(n, unreal.MovieGraphAudioOutputNode)]
    enabled = [n for n in found if not n.is_disabled()]
    if not found:
        raise AudioEditsError(NO_AUDIO)
    if len(enabled) > 1 or (not enabled and len(found) > 1):
        raise AudioEditsError(AUDIO_SEVERAL.format(n=len(enabled) or len(found)))
    return (enabled or found)[0]


def _exposed(node, name):
    """The names of ``node``'s pins that feed the property ``name``, as UE holds them (``FrameCount``, ``bFlush...``)."""
    wanted = name.replace("_", "")
    return [info.name for info in node.get_exposed_properties()
            if str(info.name).replace("_", "").lower() in (wanted, "b" + wanted)]


def _take_back(node, name):
    """Stop exposing the property ``name``, whose wired value would win over the node's own; whether that worked."""
    for pin in _exposed(node, name):  # UE raises for a property that is not exposed
        node.unpromote_property_from_pin(pin)
    return not _exposed(node, name)


def _no_frames_after_a_shot(dup, edits):
    """Frame Count 0 on every path tracer node (#741), first un-exposed where it is a pin: a wired value would win."""
    for node in edits.graph_nodes(dup, unreal.MovieGraphPathTracerRenderPassNode):
        if not _take_back(node, "frame_count"):
            raise AudioEditsError(FRAME_COUNT_EXPOSED)
        edits.override(node, "frame_count", 0)


def _keep_the_whole_sound(dup, edits):
    """No Set Console Variable node of the copy sets ``SOUND_START_CVAR`` (#834)."""
    for node in edits.graph_nodes(dup, unreal.MovieGraphSetCVarValueNode):
        if str(edits.prop(node, "name")).strip().casefold() == SOUND_START_CVAR.casefold():
            node.set_disabled(True)


def _no_flush_graph(dup, warnings, edits):
    """No Game Overrides node of the copy flushes the streaming (#844), whoever asked for it."""
    wired = False
    for node in edits.graph_nodes(dup, unreal.MovieGraphGlobalGameOverridesNode):
        wired = not _take_back(node, FLUSH) or wired
        edits.override(node, FLUSH, False)
    if wired and FLUSHES not in warnings:
        warnings.append(FLUSHES)
    unreal.log(f"[SethlansPrep] {FLUSH}: {'a pin of the preset, which could not be taken off' if wired else NOT_FOR_SOUND}")


def _no_flush_legacy(dup, warnings, edits):
    """The copy's Game Overrides do not flush the streaming (#844); added with the class defaults, the values Unreal uses
    without the setting, when the preset has none. The renderer takes the first enabled one, a class derived from it
    included (``FindOrGetDefaultSettingForShot``, ``FindSettingByClass`` with ``bExactMatch`` false), as this does."""
    setting = dup.find_or_add_setting_by_class(unreal.MoviePipelineGameOverrideSetting)
    edits.prop(setting, FLUSH)  # a missing one fails here, by name
    setting.set_editor_property(FLUSH, False)
    unreal.log(f"[SethlansPrep] {FLUSH}: {NOT_FOR_SOUND}")


def _graph(dup, params, warnings, edits):
    nodes = edits.graph_nodes(dup, unreal.MovieGraphNode)
    keep = _audio_node(nodes)
    keep.set_disabled(False)
    edits.override(keep, "file_name_format", params["file_name_format"])
    for node in nodes:
        if node is not keep and isinstance(node, unreal.MovieGraphFileOutputNode) and not node.is_disabled():
            node.set_disabled(True)
    globals_ = edits.graph_nodes(dup, unreal.MovieGraphGlobalOutputSettingNode)
    edits.normalise_graph(globals_)
    for node in globals_:
        edits.set_size(node, WIDTH, HEIGHT)
    sampling = [n for n in edits.graph_nodes(dup, unreal.MovieGraphSamplingMethodNode) if not n.is_disabled()]
    if not sampling:
        raise AudioEditsError(NO_SAMPLING)
    for node in sampling:
        edits.override(node, "temporal_sample_count", TEMPORAL)
    _no_frames_after_a_shot(dup, edits)
    _keep_the_whole_sound(dup, edits)
    _no_flush_graph(dup, warnings, edits)


def _legacy(dup, warnings, edits):
    wave = dup.find_or_add_setting_by_class(unreal.MoviePipelineWaveOutput, True)
    wave.set_is_enabled(True)
    edits.prop(wave, "file_name_format_override")  # present on UE 5.8.4's wave output; a missing one fails here
    wave.set_editor_property("file_name_format_override", "")
    for setting in dup.get_all_settings():
        if isinstance(setting, unreal.MoviePipelineOutputBase) and not isinstance(setting, unreal.MoviePipelineWaveOutput):
            setting.set_is_enabled(False)
    out = dup.find_or_add_setting_by_class(unreal.MoviePipelineOutputSetting)
    edits.normalise_legacy(out)
    out.set_editor_property("output_resolution", unreal.IntPoint(WIDTH, HEIGHT))
    aa = dup.find_setting_by_class(unreal.MoviePipelineAntiAliasingSetting)  # enabled only: a disabled one is unused
    if aa is None:
        aa = dup.find_or_add_setting_by_class(unreal.MoviePipelineAntiAliasingSetting, True)
        aa.set_is_enabled(True)
    aa.set_editor_property("temporal_sample_count", TEMPORAL)
    edits.prop(aa, "use_camera_cut_for_warm_up")  # a missing one fails here, by name
    aa.set_editor_property("use_camera_cut_for_warm_up", False)  # #731: else the sound runs ahead at every cut
    _no_flush_legacy(dup, warnings, edits)


def _refuse_sound_cvars(dup, kind, warnings, edits):
    """The preset's own console variable setting or Set Console Variable nodes must not set ``SOUND_CVARS``."""
    names, uses_presets = edits.preset_cvars(dup, kind)
    for name in names:
        for wanted in SOUND_CVARS:
            if name.casefold() == wanted.casefold():
                raise AudioEditsError(SETS_SOUND_CVAR.format(name=wanted))
    if uses_presets:
        warnings.append(CVAR_PRESETS)


def apply(dup, kind, params, warnings, edits):
    """FR-SA-2 on the duplicate ``dup`` of kind ``graph`` or ``legacy``; ``AudioEditsError`` when it cannot be made."""
    _refuse_sound_cvars(dup, kind, warnings, edits)
    if kind == "graph":
        _graph(dup, params, warnings, edits)
    else:
        _legacy(dup, warnings, edits)
    return {}


def using(edits):
    """``apply`` as the prep calls every duplicate edit, with the edits module's helpers bound in."""
    def edit(dup, kind, params, warnings):
        return apply(dup, kind, params, warnings, edits)
    return edit

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Texture streaming on the farm's copies of a preset (#732).

Runs in UE 5.8's embedded Python, loaded by the prep script from one fixed
file (``importlib.util.spec_from_file_location``, never through
``sys.path``). Data, not a worker module: it imports only ``unreal``.

A render that does not fit a card with every texture loaded in full can fit
with texture streaming on. The Movie Render Queue's Game Overrides setting
decides it: ``Disabled`` (its class default, and what an executor's own
transient setting has when the preset has none) turns streaming off,
``Fully Load`` leaves it on and waits for the textures each frame uses.

* ``possible(preset, kind, word, edits)``: whether ``forcing`` could change
  how this preset renders. It only reads the preset.
* ``forcing(edit, preset, kind, facts, edits)``: ``edit`` with ``Fully Load``
  on top, for every copy. It checks the preset first, and each copy after; what
  it returns for a copy is read back from that copy.
* ``ask(dup)`` (#826): the copies of a memory test also let Unreal print the
  value of ``r.TextureStreaming`` into the render's log. Movie Render Queue
  runs these commands when a queue job starts to render, after the preset's
  own settings, Game Overrides included, are applied
  (``MoviePipeline.cpp:217-222``, by ``GetPriority``;
  ``MoviePipelineConsoleVariableSetting.cpp:270-276``). A variable's name
  alone only prints it; nothing is changed. The worker reads the line.

Only a legacy config (Movie Render Queue) is changed: a Movie Render Graph
renders with streaming on unless its preset says otherwise. A preset whose
console variables name ``r.TextureStreaming`` keeps its own choice. ``Fully
Load`` never sets that variable, so a project that has streaming off stays
without it.

The exact class is asked for everywhere: the executor adds its transient
setting, with streaming off, next to a derived one.
"""
import unreal

CVAR = "r.TextureStreaming"
FORCED = ("preset", "fully_load")  # the facts module's words for a copy that was changed
NOT_LEGACY = "Texture streaming can only be switched on for a Movie Render Queue preset; this one is a Movie Render Graph."
SETS_CVAR = "The preset sets r.TextureStreaming itself, so Sethlans cannot switch texture streaming on for it."
NO_SETTING = ("Sethlans could not switch texture streaming on: the preset's Game Overrides are missing, switched off or "
              "of another class.")
NOT_HELD = "Texture streaming did not stay on in the farm's copy of the preset."
NOT_ASKED = "The farm's copy of the preset did not keep the command that shows whether texture streaming is on."


class StreamingError(RuntimeError):
    """Streaming that cannot be switched on; the text is fixed: safe to report. Never the project's failure: a machine
    whose own test fitted renders the same frames without it."""


def _names_cvar(preset, kind, edits):
    names, _uses_presets = edits.preset_cvars(preset, kind)
    return any(name.casefold() == CVAR.casefold() for name in names)


def possible(preset, kind, word, edits):
    """``word`` is the preset's texture streaming from the facts module (``off``: Game Overrides that disable it, or
    none at all)."""
    if kind != "legacy" or word != "off":
        return False
    cls = unreal.MoviePipelineGameOverrideSetting
    setting = preset.find_setting_by_class(cls, True)
    return (setting is None or type(setting) is cls) and not _names_cvar(preset, kind, edits)


def force(dup):
    """Set ``Fully Load`` on the copy's Game Overrides (added with the class defaults, the values of the executor's own,
    when the preset has none); every other value stays."""
    cls = unreal.MoviePipelineGameOverrideSetting
    setting = dup.find_or_add_setting_by_class(cls, True)  # True: a disabled one is found too, and refused
    if type(setting) is not cls or not setting.is_enabled():
        raise StreamingError(NO_SETTING)
    wanted = unreal.MoviePipelineTextureStreamingMethod.FULLY_LOAD
    setting.set_editor_property("texture_streaming", wanted)
    if setting.get_editor_property("texture_streaming") != wanted:
        raise StreamingError(NOT_HELD)


def ask(dup):
    """#826: print ``CVAR`` as the last start command, after any the preset has. A disabled setting is not found, so
    a second, enabled one is added: switching on the preset's own would apply its values too."""
    setting = dup.find_or_add_setting_by_class(unreal.MoviePipelineConsoleVariableSetting)
    if setting is None:
        raise StreamingError(NOT_ASKED)
    commands = [str(command) for command in setting.get_editor_property("start_console_commands")] + [CVAR]
    setting.set_editor_property("start_console_commands", commands)
    if [str(command) for command in setting.get_editor_property("start_console_commands")] != commands:
        raise StreamingError(NOT_ASKED)


def forcing(edit, preset, kind, facts, edits):
    """``edit`` as the prep calls it on every copy, then ``force`` (and ``ask`` for a memory test); each copy must read
    back as ``FORCED``."""
    if kind != "legacy":
        raise StreamingError(NOT_LEGACY)
    if _names_cvar(preset, kind, edits):
        raise StreamingError(SETS_CVAR)

    def forced(dup, kind, params, warnings):
        out = dict(edit(dup, kind, params, warnings))
        force(dup)
        if params["mode"] == "prepare_pilot":
            ask(dup)
        read = facts.game_overrides(dup, kind, warnings)
        if read != FORCED:
            raise StreamingError(NOT_HELD)
        out["game_overrides"], out["texture_streaming"] = read
        return out
    return forced

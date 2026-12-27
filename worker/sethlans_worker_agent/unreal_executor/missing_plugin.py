# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The error for a project that does not turn on Movie Render Queue itself (issue #482).

Two ways to the same message; the run is never refused beforehand (Movie Render Queue can also come
from another project plugin), the failure is diagnosed afterwards:

* the log signature: only the prep, discovery and sound-export launches (``-run=pythonscript``) are
  commandlets. When the project's plugins do not load ``PythonScriptPlugin`` (which ``MovieRenderPipeline``
  brings in through ``SequencerScripting``), UE 5.8.4 logs ``pythonscriptCommandlet looked like a
  commandlet, but we could not find the class.`` and exits at once (``LaunchEngineLoop.cpp``). The
  ``commandlet_class_missing`` rule counts it. The render (``-game``) and the warm-up (editor,
  ``-ExecCmds``) can never print it;
* the prep script's marker: the project turns on the Python plugin but gets ``MovieRenderPipeline`` only
  through a plugin the farm turns off (the Sethlans plugin). The script finds ``unreal.MoviePipelineQueue``
  missing and fails with ``MARKER`` as its error text; ``translate`` swaps it for the message.

The farm launches with the Sethlans plugin off, so a plugin the project got only through it is missing there.
"""
import glob
import json
import os
import re
from typing import Optional

from sethlans_worker_agent.unreal_executor.outcomes import PROJECT, JobFailure

RULE_NAME = 'commandlet_class_missing'
SIGNATURE = 'looked like a commandlet, but we could not find the class'
FARM_PLUGIN = 'MovieRenderPipeline'
MARKER = 'sethlans_missing_plugin: MovieRenderPipeline'   # the prep script's error text (ue_scripts/sethlans_prepare_queue.py)

MESSAGE = ("The project must turn on Movie Render Queue ({plugin}) itself{where}. The farm turns the Sethlans plugin "
           "off and cannot rely on another plugin turning it on, so Unreal could not start the render. "
           "Enable it in Edit > Plugins (that writes it into the project file) and send the project again.")
LISTED_MESSAGE = ("The project file {name} lists Movie Render Queue ({plugin}) as enabled, but Unreal did not load it "
                  "on the farm. Check the plugin entry's platform and target allow-lists in the project file.")


def json_field(entry: dict, key: str):
    """The value of ``key`` in ``entry``, the key matched case-insensitively (as Unreal reads the file)."""
    for name, value in entry.items():
        if isinstance(name, str) and name.lower() == key.lower():
            return value
    return None


def first_keys(pairs):
    """An object with the first of any repeated key (the engine's reader keeps the first)."""
    result = {}
    for key, value in pairs:
        result.setdefault(key, value)
    return result


_LEADING_INT = re.compile(r'\s*[+-]?([0-9]+)')


def is_enabled(value) -> bool:
    """The engine's ``TryGetBoolField``: a bool, a non-zero number, or text through ``ToBool``.
    Copied from ``unreal_plugin/.../sethlans_unreal/core/facts.py`` (``_is_enabled``); worker code does not import it."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if not isinstance(value, str):
        return False
    word = value.lower()
    if word in ('true', 'yes', 'on'):
        return True
    if word in ('false', 'no', 'off'):
        return False
    found = _LEADING_INT.match(value)
    return found is not None and found.group(1).lstrip('0') != ''


def _project_state(project_dir):
    """``(file name, enabled)``: the one readable ``.uproject`` and whether its first ``MovieRenderPipeline``
    entry is enabled, read as Unreal does: ``Plugins`` is an exact key, ``Name`` and ``Enabled`` ignore case, the
    first of a repeated key wins. ``None`` when there is no single readable file."""
    try:
        files = sorted(glob.glob(os.path.join(str(project_dir), '*.uproject')))
        if len(files) != 1:
            return None
        with open(files[0], encoding='utf-8-sig') as handle:
            data = json.load(handle, object_pairs_hook=first_keys)
        plugins = data.get('Plugins') or []
        for entry in plugins:
            name = json_field(entry, 'Name') if isinstance(entry, dict) else None
            if isinstance(name, str) and name.lower() == FARM_PLUGIN.lower():
                return os.path.basename(files[0]), is_enabled(json_field(entry, 'Enabled'))
        return os.path.basename(files[0]), False
    except (OSError, ValueError, RecursionError, AttributeError, TypeError):
        return None


def message(project_dir=None) -> str:
    """The job's error text; the file name hint only when the ``.uproject`` is readable."""
    state = _project_state(project_dir) if project_dir is not None else None
    if state is not None and state[1]:
        return LISTED_MESSAGE.format(name=state[0], plugin=FARM_PLUGIN)
    where = f" (not enabled in {state[0]})" if state is not None else ''
    return MESSAGE.format(plugin=FARM_PLUGIN, where=where)


def failure_for(rule_counts, project_dir=None) -> Optional[JobFailure]:
    """The ``JobFailure`` for a launch whose log hit the signature, else ``None``."""
    if not rule_counts.get(RULE_NAME):
        return None
    return JobFailure(message(project_dir), PROJECT)


def translate(error: str, project_dir=None) -> str:
    """``message`` when a prep script's ``error`` is ``MARKER``, else ``error`` unchanged."""
    return message(project_dir) if error.strip() == MARKER else error

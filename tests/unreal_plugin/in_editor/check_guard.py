# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Test 23, the part that runs in Unreal (UP-PL-3): in a commandlet or in ``-game``, ``init_unreal.py`` started
nothing.

The runner starts this script twice, as a ``-run=pythonscript`` commandlet and through ``-ExecCmds="py <script>,quit"``
with ``-game -nullrhi``. It checks, before it imports anything of the plugin itself, that ``init_unreal.py`` ran
(``sethlans_unreal.core.launch`` is loaded) and that no glue module is. It also checks that the launch rule reads
this very command line as not an interactive editor, and records, for the spec, whether ``unreal.is_editor`` exists
and what it returns here (it is looked up in the module's ``vars``: the name is on no list until a run shows it).
The runner then checks the editor log (no ``Sethlans:`` line) and the isolation profile (no plugin folder).
"""
import os
import sys

import unreal

sys.path.insert(0, os.environ["SETHLANS_EDITOR_TEST_SCRIPTS"])
from _report import finish, load_params, new_report, record, run  # noqa: E402

LAUNCH = "sethlans_unreal.core.launch"
GLUE = "sethlans_unreal.glue"
IS_EDITOR = "is_editor"


def init_ran():
    return LAUNCH in sys.modules, f"{LAUNCH} in sys.modules: {LAUNCH in sys.modules}"


def no_glue():
    loaded = sorted(name for name in sys.modules if name == GLUE or name.startswith(GLUE + "."))
    return not loaded, f"glue modules loaded: {loaded}"


def launch_rule(command_line):
    from sethlans_unreal.core.launch import interactive_editor
    return not interactive_editor(command_line), f"command line: {command_line}"


def launch_rule_without_unattended(command_line):
    """The same line with ``-unattended`` removed: the rule must still say not an editor, by ``-game`` or ``-run=``."""
    from sethlans_unreal.core.launch import interactive_editor
    stripped = " ".join(token for token in command_line.split() if token.lower() != "-unattended")
    return not interactive_editor(stripped), f"command line: {stripped}"


def is_editor_evidence():
    """``(exists, repr of its answer or the error)``; evidence only."""
    function = vars(unreal).get(IS_EDITOR)
    if function is None:
        return False, "missing"
    try:
        return True, repr(function())
    except Exception as exc:  # recorded, never raised
        return True, f"{type(exc).__name__}: {exc}"


def main():
    params = load_params()
    report = new_report(23)
    record(report, "mode", params["mode"])
    run(report, "init_unreal.py ran", init_ran)
    run(report, "no glue module loaded", no_glue)
    run(report, "the launch rule reads this line as not an editor", launch_rule, unreal.SystemLibrary.get_command_line())
    run(report, "and without -unattended", launch_rule_without_unattended, unreal.SystemLibrary.get_command_line())
    exists, answer = is_editor_evidence()
    record(report, "unreal.is_editor", {"exists": exists, "answer": answer})
    finish(report)


main()  # the commandlet runs the file; it is never imported

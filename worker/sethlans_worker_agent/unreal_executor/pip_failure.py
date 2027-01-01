# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Says so when Unreal could not install the Python packages of a project's plugins (#801).

Unreal goes on without the packages and says nothing itself: it drops the result of the install
(``PythonScriptPlugin.cpp:1370``), and what ``pip`` writes is logged as it comes, with words that are not
Unreal's (``PipRunnable.cpp:146``). But it logs each of its steps before it starts it (``PipInstall.cpp:781``), and
it goes to the next step only when the one before worked (``PipInstall.cpp:54-84, 424-462, 557-568, 707-729,
818-830``, 5.8.4):

    make the environment -> add Unreal's own helpers to it -> read which packages are missing
    -> install these -> read again which are missing

So a start in which these steps went well reads the list once, and once more when it had something to install. One
that reads it less often stopped at a step that failed, or ended during it. The rules of ``log_validation`` count the
lines. Not seen here: a list that Unreal could not read (that step is then the last one, as when all is installed),
and packages that the project itself tells Unreal not to install.
"""
import re
from dataclasses import replace
from typing import Iterable

STEP, READ, INSTALL, NOT_STARTED = 'pip_step', 'pip_list_read', 'pip_install', 'pip_not_started'
_COMMAND = 'LogPython: Running python command: python '
PATTERNS = {   # rule name -> the literal text of its line
    STEP: _COMMAND,
    READ: _COMMAND + '-m ue_parse_plugin_reqs ',
    INSTALL: _COMMAND + '-m pip install --disable-pip-version-check ',   # the helpers' own install has other options
    NOT_STARTED: 'LogPython: Error: Unable to create python process',
}
# How a start ended that was not stopped from outside, by a person or by the worker for another reason.
_OWN_END = ('exited', 'exited_after_grace', 'timeout', 'hang', 'fatal')

WARNING = ("Unreal could not install the Python packages that plugins of this project need, so these plugins may not "
           "work. Often the computer that rendered this job has no internet connection; Unreal's log of this job says "
           "what went wrong.")


def rules(make) -> tuple:
    """The log rules, made with ``log_validation``'s ``make(name, pattern, severity, literals=)``."""
    return tuple(make(name, re.escape(text), 'info', literals=(text,)) for name, text in PATTERNS.items())


def failed(run) -> bool:
    """Whether the packages were not installed in one start of Unreal (a ``phases.PhaseRun``)."""
    counts = run.outcome.rule_counts
    if run.outcome.reason not in _OWN_END or not counts.get(STEP):
        return False
    return bool(counts.get(NOT_STARTED)) or counts.get(READ, 0) <= counts.get(INSTALL, 0)


def warnings(runs: Iterable) -> tuple:
    """The job's warning when any of its starts had to do without the packages."""
    return (WARNING,) if any(failed(run) for run in runs) else ()


def explained(outcome, runner):
    """A failed job's ``delivery.Outcome`` with the packages named in its reason, when its last start lacked them."""
    runs = runner.runs if runner is not None else ()
    if outcome.kind != 'error' or not runs or not failed(runs[-1]):
        return outcome
    return replace(outcome, message=f"{outcome.message} Also: {WARNING}")

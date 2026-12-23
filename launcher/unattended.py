# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``sethlans --setup-file <path> [--setup-only] [--setup-result <file>]`` (FR-LN-5, FR-UA-5, FR-UA-8).

Unattended setup runs before the launcher loop, so it starts no Caddy,
setup token, tray or browser (FR-UA-5). :func:`run`:

1. creates the result file first, when one is asked for
   (``launcher.result_file``: new, owner-only, exclusive, never a link),
   so a bad path changes nothing;
2. refuses the Windows SYSTEM account (``launcher.account_check``,
   FR-IN-1): setup is per user, and SYSTEM's settings folder is nobody's;
3. takes the launcher's single-instance lock, through
   ``take_lock`` from ``run_launcher``, and keeps it for the whole run, so
   the setup page of a running launcher and an unattended run never both
   write ``sethlans.ini``; a lock held by another launcher is refused;
4. runs ``run_manager --setup --answers <path>``
   (``launcher.unattended_child``: the one child given the
   ``SETHLANS_SETUP_*`` values, FR-LN-7; stop signals and the time limit
   stop it with every process it started);
5. writes the result to the result file and prints a short summary. If
   anything unforeseen happens, or a signal arrives outside step 4's
   window, the result file still gets a result: the outcome when there
   is one, else a failure.

The exit code is the child's: 0 saved or skipped, 1 invalid answers, 2 a
failure. Every refusal here (result file, SYSTEM, lock, a child that
gives no result line or an unknown code, a stop) is 2. The result is
``{"ok", "mode", "errors"}``, plus ``"skipped"`` when nothing was applied. It never holds a secret: the errors are
the child's validation sentences or the fixed texts here.

Without ``--setup-only``, ``run_launcher`` goes on into the loop after
exit 0. A saved setup sets ``Outcome.setup_kind`` to
``SETUP_UNATTENDED`` (the first start counts as right after a setup, and
the browser opens on the first ``RUNNING``, FR-LN-2); a skipped one
applied nothing, so it is a normal start.
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Callable, Mapping, Optional

from launcher.account_check import system_refusal
from launcher.leftovers import StillRunning
from launcher.result_file import ResultFile
from launcher.unattended_child import EXIT_FAILED, EXIT_SAVED, Outcome, failed, failed_result, run_child

__all__ = ["ALREADY_RUNNING", "EXIT_FAILED", "EXIT_SAVED", "Outcome", "failed_result", "run"]

logger = logging.getLogger(__name__)

ALREADY_RUNNING = ("Sethlans is already running for this account. Stop it first (Quit in the tray, or a stop "
                   "signal where it runs without one). Nothing was changed.")
UNFORESEEN = "Unattended setup stopped on an unexpected error; see the launcher log."


def _locked_run(answers: Path, setup_env: Mapping[str, str], take_lock: Callable[[], Optional[Path]]) -> Outcome:
    """Steps 2 to 4."""
    refusal = system_refusal()
    if refusal:
        return failed(refusal)
    try:
        settings_dir = take_lock()
    except StillRunning as exc:  # #610: what an earlier launcher left could not be ended
        return failed(str(exc))
    except Exception as exc:  # noqa: BLE001 - the settings folder could not be made or locked
        logger.exception("The settings folder could not be prepared")
        return failed(f"The settings folder could not be prepared: {exc}. Nothing was changed.")
    if settings_dir is None:
        return failed(ALREADY_RUNNING)
    return run_child(answers, setup_env, Path(settings_dir) / "logs")


def _print(outcome: Outcome) -> None:
    result = outcome.result
    if outcome.skipped:
        print(f"Unattended setup: nothing applied. {outcome.skipped}")
    elif result["ok"]:
        print(f"Unattended setup saved (mode {result.get('mode')}).")
    else:
        for error in result["errors"]:
            print(f"[ERROR] {error}", file=sys.stderr)
        print(f"Unattended setup was not saved (exit {outcome.code}).", file=sys.stderr)


def _write(result_file: ResultFile, outcome: Outcome) -> Outcome:
    """Step 5; a file that cannot be written makes the run a failure (the setup's own end is named)."""
    try:
        result_file.write(outcome.result)
    except OSError as exc:
        logger.error("The setup result file %s could not be written: %s", result_file.path, exc)
        return Outcome(EXIT_FAILED, failed_result(
            f"The setup result file could not be written ({exc}); the setup itself ended with exit {outcome.code}."))
    return outcome


def _close(result_file: Optional[ResultFile], outcome: Optional[Outcome]) -> None:
    """Every path: the file holds a result (a failure when there is no outcome) and is closed."""
    if result_file is None:
        return
    try:
        if not result_file.written:
            result_file.write(outcome.result if outcome is not None else failed_result(UNFORESEEN))
    except OSError as exc:
        logger.error("The setup result file %s could not be written: %s", result_file.path, exc)
    finally:
        result_file.close()


def run(answers: str, result_path: Optional[str], setup_env: Mapping[str, str],
        take_lock: Callable[[], Optional[Path]]) -> Outcome:
    """Run ``--setup-file`` to the end of setup (module doc); never raises for a refusal.

    ``take_lock`` prepares the settings folder and takes the launcher's
    lock: the folder, or ``None`` when another launcher holds the lock.
    """
    result_file = outcome = None
    if result_path is not None:
        try:
            result_file = ResultFile.create(result_path)
        except OSError as exc:
            outcome = failed(f"The setup result file could not be created ({exc}). Nothing was changed.")
            _print(outcome)
            return outcome
    try:
        try:
            outcome = _locked_run(Path(os.path.abspath(answers)), setup_env, take_lock)
        except Exception:  # noqa: BLE001 - one result and exit 2 for anything unforeseen
            logger.exception("Unattended setup failed")
            outcome = failed(UNFORESEEN)
        if result_file is not None:
            outcome = _write(result_file, outcome)
    finally:
        _close(result_file, outcome)
    _print(outcome)
    return outcome

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Reset setup (FR-RS-1, FR-RS-2).

* :func:`reset_running`, from the tray while Sethlans runs (the tray
  asks for the confirmation):
  1. stops the worker, then the manager, the way Quit does;
  2. stops the broadcaster and deletes ``broadcaster_params.json``;
  3. removes ``[setup] completed_at`` and nothing else.
  The loop then enters ``SETUP`` with a fresh token
  (:func:`reset_and_decide`).
* ``sethlans --reset-setup``: refused while Sethlans runs (the
  single-instance lock of this settings folder is held), with
  :data:`REFUSED` and nothing changed; otherwise :func:`reset_stopped`
  resets at once with no prompt (the flag is the confirmation), and the
  launcher starts into ``SETUP``.

A ``sethlans.ini`` that exists but cannot be used is never changed or
replaced: the reset says why it did not happen, and the loop shows the same
reason in ``FAILED`` (#928).

Nothing is deleted but those two things (FR-RS-2): the database, the
data folder and every other setting stay.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Optional

from launcher import cascade, setup_state, supervision
from launcher import loop_decisions as ld
from launcher.broadcaster_supervisor import BROADCASTER_PARAMS_FILENAME, broadcaster_params_dir
from launcher.loop_context import LoopContext
from shared.settings_file import SettingsFileError, unusable_reason

logger = logging.getLogger(__name__)

REFUSED = ("Sethlans is running. Use Reset in the tray, or quit Sethlans first. "
           "Nothing was changed.")
DONE = "Setup was reset. Sethlans starts setup now."


def reset_running(ctx: LoopContext) -> None:
    """Reset from the tray (module doc, steps 1-3)."""
    logger.info("Reset setup: stopping the worker and the manager")
    cascade.cascade_quit(ctx.worker, ctx.manager, None, second_quit_check=ctx.second_quit_check)
    ctx.worker = ctx.manager = None
    supervision.stop_broadcaster(ctx.params_dir)
    removed = setup_state.remove_completed_at()
    ctx.setup_kind = None
    ctx.token = None
    logger.info("Reset setup: completed_at %s", "removed" if removed else "was not set")


def reset_and_decide(ctx: LoopContext) -> ld.Decision:
    """:func:`reset_running`, then ``SETUP``; ``FAILED`` when the settings file cannot be used (#928)."""
    try:
        reset_running(ctx)
    except SettingsFileError as exc:
        return ld.Decision(ld.FAILED, reason=unusable_reason(exc))
    return ld.Decision(ld.SETUP, token=ld.TOKEN_FRESH)


def reset_from_command_line() -> None:
    """``--reset-setup``: reset and say so, or why not; the loop that starts next then goes to ``FAILED`` (#928)."""
    try:
        reset_stopped()
    except SettingsFileError as exc:
        logger.error("Setup was not reset: %s", exc)
        print(f"[ERROR] Setup was not reset: {unusable_reason(exc)}", file=sys.stderr)
    else:
        print(DONE)


def reset_stopped(params_dir: Optional[Path] = None) -> bool:
    """``--reset-setup`` while nothing runs; True when ``completed_at`` was removed."""
    folder = broadcaster_params_dir() if params_dir is None else Path(params_dir)
    try:
        (folder / BROADCASTER_PARAMS_FILENAME).unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.warning("Could not delete the broadcaster params in %s: %s", folder, exc)
    removed = setup_state.remove_completed_at()
    logger.info("Reset setup from the command line: completed_at %s", "removed" if removed else "was not set")
    return removed

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How the manager starts the scene reader's child (Blender scenes SC-RD-2).

The child is the manager's own program with ``READ_SCENE_FLAG``: the
frozen manager executable, or ``run_manager.py`` under this interpreter
from source. ``run_manager.py`` hands the flag to :func:`dispatch` before
any Django import. This module imports no Django and nothing of the reader
until the child needs it.
"""
import sys
from typing import NoReturn, Sequence

from shared.frozen_paths import get_manager_dir, is_frozen

READ_SCENE_FLAG = '--read-scene'
EXIT_USAGE = 1  # neither EXIT_OK, EXIT_FAILED nor EXIT_OUT_OF_MEMORY: the parent reads it as a failure


def child_argv() -> list[str]:
    """The child's command line, for the manager process that starts it."""
    if is_frozen():
        return [sys.executable, READ_SCENE_FLAG]
    return [sys.executable, str(get_manager_dir() / 'run_manager.py'), READ_SCENE_FLAG]


def run_child(argv: Sequence[str]) -> NoReturn:
    """Run the child for ``argv`` (the flag alone) and exit with its code."""
    if list(argv) != [READ_SCENE_FLAG]:
        print(f"{READ_SCENE_FLAG} cannot be combined with other arguments", file=sys.stderr)
        sys.exit(EXIT_USAGE)
    from shared.blend_reader.child import main
    sys.exit(main())


def dispatch(argv: Sequence[str]) -> None:
    """Run the child when ``argv`` holds ``READ_SCENE_FLAG`` (never returns then)."""
    if READ_SCENE_FLAG in argv:
        run_child(argv)

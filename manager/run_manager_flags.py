# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``run_manager.py``'s flags that run before any Django import.

* ``--read-scene``: the scene reader's child (Blender scenes SC-RD-2;
  ``shared.blend_reader.launch``). No Django, no settings file, no data
  folder: one JSON request on stdin, one reply on stdout.
* ``--setup`` (``--answers``) / ``--hash-password``: setup mode loads
  ``settings_setup`` (no database, no ``workers`` app), so it must start
  before ``run_manager.py`` pulls in the running manager's modules
  (``--answers`` alone is refused there: it needs ``--setup``).
"""
import sys
from typing import Sequence

from shared.blend_reader import launch as scene_reader

SETUP_FLAGS = frozenset({'--setup', '--hash-password', '--answers'})


def dispatch_before_django(argv: Sequence[str]) -> None:
    """Run the flag's program and exit; return only when ``argv`` holds none of them."""
    scene_reader.dispatch(argv)
    if not SETUP_FLAGS & set(argv):
        return
    from sethlans_manager.setup_mode import main as setup_main
    sys.exit(setup_main(argv))

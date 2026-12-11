# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the plugin does when an interactive editor starts (UP-CPP-3, UP-NET-2): checks the C++ module's stamp and
clears the old work folders.  It reads no other file and registers no callback."""
import os
import time

import unreal

from .._build import SOURCE_DIGEST
from ..core.child_cleanup import clean_outbox
from ..core.errors import AddonError
from ..core.paths import check_folder, user_folder
from ..core.preflight import TEXTS
from . import editor_facts


def stamp():
    """The C++ module's build stamp, or ``None`` when the class or its function is missing (not an error)."""
    if not hasattr(unreal, "SethlansUnrealBuildInfo") or not hasattr(unreal.SethlansUnrealBuildInfo, "get_build_stamp"):
        return None
    return unreal.SethlansUnrealBuildInfo.get_build_stamp()


def _warn(text):
    unreal.log_warning(f"Sethlans: {text}")


def _check_stamp():
    if stamp() != SOURCE_DIGEST:  # a missing stamp is None, never equal
        _warn(TEXTS['UP-PF-W6'])


def _clean_work_folders():
    project_file = editor_facts.project_file()
    if project_file is None:  # an editor with no project
        return
    try:
        folder = user_folder()
    except AddonError as exc:
        _warn(str(exc))
        return
    try:
        check_folder(folder, os.path.dirname(project_file))
    except AddonError:  # shown by the pre-flight check (UP-PF-E14)
        return
    clean_outbox(folder, time.time())


def start():
    """The start-up steps, in order."""
    _check_stamp()
    _clean_work_folders()

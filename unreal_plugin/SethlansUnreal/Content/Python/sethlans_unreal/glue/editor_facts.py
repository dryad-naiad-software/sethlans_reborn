# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the editor knows about its project, read on the game thread (UP-PF-1)."""
import os

import unreal

from ..core.facts import EditorFacts, project_plugin_names, read_uproject
from . import startup


def project_file():
    """The open ``.uproject`` as a full path, or ``None`` for an editor with no project (the full path of an empty
    path would be the engine folder)."""
    path = unreal.Paths.get_project_file_path()
    if not path:
        return None
    return os.path.normpath(unreal.Paths.convert_relative_path_to_full(path))


def project_dir():
    """The folder that holds the ``.uproject`` (UP-ZIP-1), or ``""`` with no project."""
    path = project_file()
    return "" if path is None else os.path.dirname(path)


def engine_version():
    """``get_engine_version()`` as returned; the plugin's build is ``rules.editor_build`` of it."""
    return unreal.SystemLibrary.get_engine_version()


def dirty_packages():
    """The names of the unsaved content and map packages, de-duplicated and sorted."""
    packages = (list(unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages())
                + list(unreal.EditorLoadingAndSavingUtils.get_dirty_map_packages()))
    return tuple(sorted({package.get_name() for package in packages}))


def read(jobs):
    """The ``EditorFacts`` for ``jobs`` (the queue's ``JobFacts``)."""
    path = project_file()
    folder = "" if path is None else os.path.dirname(path)
    uproject, error = None, ""
    if path is not None:
        try:
            uproject = read_uproject(path)
        except ValueError as exc:
            error = str(exc)
    return EditorFacts(
        engine_version(), path or "", folder, build_stamp=startup.stamp(), dirty_packages=dirty_packages(),
        jobs=jobs, uproject=uproject, uproject_error=error,
        project_plugins=project_plugin_names(folder) if folder else ())

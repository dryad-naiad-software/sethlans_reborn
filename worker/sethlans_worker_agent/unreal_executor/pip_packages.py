# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The folder in which Unreal installs the Python packages of a project's plugins (#799).

When a plugin that is turned on asks for Python packages, every start of Unreal
makes sure of a virtual environment in ``<project>/Intermediate/PipInstall``
(``PipInstall.cpp``, 5.8.4). On Linux and macOS such an environment has links by
nature: ``bin/python*`` to the engine's Python and, on 64-bit Linux, ``lib64``.
Unreal reads no configuration there, so the check of the project's files before
each start (``zen_guard``) leaves out what is in this one folder: its links and
the files of the packages.

There is one way Unreal would read an ini file in it: a project may name any
folder as a place for plugins (``AdditionalPluginDirectories``), and a plugin
brings its own config. No Python package has a ``.uplugin`` file, so a folder
that holds one is checked like the rest of the project.

It makes no difference whether the folder came with the project or was made by
Unreal: a project's archive cannot hold a link, and Unreal looks for packages
there in the same way.
"""
import os

from sethlans_worker_agent.project_archive import fs_safe

FOLDER = 'Intermediate/PipInstall'


def _holds_a_plugin(folder: str) -> bool:
    """Whether a ``.uplugin`` file is anywhere below ``folder``; no link is followed.

    Unreal follows folder links here on Linux; the venv's only one, lib64, leads to lib, which is searched."""
    pending = [folder]
    while pending:
        with os.scandir(fs_safe.long_path(pending.pop())) as entries:
            for entry in entries:
                if entry.name.lower().endswith('.uplugin'):
                    return True
                if entry.is_dir(follow_symlinks=False) and not entry.is_junction():
                    pending.append(entry.path)
    return False


def walk_project(project_dir) -> fs_safe.TreeListing:
    """``fs_safe.walk_tree`` of a project without what is in ``FOLDER``; raises on a link anywhere else."""
    listing = fs_safe.walk_tree(project_dir, unopened=FOLDER)
    if FOLDER in listing.dirs and _holds_a_plugin(os.path.join(os.fspath(project_dir), *FOLDER.split('/'))):
        return fs_safe.walk_tree(project_dir)
    return listing

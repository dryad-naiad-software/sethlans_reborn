# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Deleting an e2e temp folder that may hold the worker's scene cache (#435).

The worker makes its cached scene files read-only (Blender scenes
SC-WK-3). On Windows ``shutil.rmtree`` cannot delete a read-only file, and
the old ``ignore_errors=True`` teardowns left the whole temp folder behind
without a word.

``remove_tree`` deletes with the worker's own
``project_archive.fs_safe.remove_tree``: it never follows a link or a
junction (it removes the link itself) and deletes read-only files without
changing their attribute, which hard links outside the tree share. It does
not delete read-only folders, so the folders of the tree are first made
writable by their owner; that walk prunes links and junctions, so nothing
outside the tree is touched.

A teardown should not hide the test's own failure, so by default a folder
that still cannot be removed is logged at WARNING. ``strict=True`` raises
``OSError`` instead, for folders that must not survive (a worker's config
holds its API token).
"""

import logging
import os
import stat

from sethlans_worker_agent.project_archive import fs_safe

logger = logging.getLogger(__name__)


def _is_link(path):
    return os.path.islink(path) or os.path.isjunction(path)


def _writable_dir(path):
    try:
        os.chmod(path, stat.S_IRWXU)
    except OSError:
        pass  # fs_safe.remove_tree reports whatever is still in the way


def _make_folders_writable(root):
    """Give the owner write access to ``root`` and every real folder under it, never past a link or junction."""
    _writable_dir(root)
    for folder, dirs, _files in os.walk(root):
        dirs[:] = [name for name in dirs if not _is_link(os.path.join(folder, name))]
        for name in dirs:
            _writable_dir(os.path.join(folder, name))


def remove_tree(path, *, strict=False):
    """Delete the folder ``path`` with its read-only files and folders; nothing to do when it is gone."""
    path = os.fspath(path)
    if not os.path.lexists(path):
        return
    if not _is_link(path):
        _make_folders_writable(path)
    if fs_safe.remove_tree(path):
        return
    message = f"Could not remove {path}; fs_safe logged why"
    if strict:
        raise OSError(message)
    logger.warning(message)

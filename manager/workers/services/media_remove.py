# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Safe removal of folders and files under ``MEDIA_ROOT`` (#393), and of
scene folders and files under ``SCENE_ROOT`` with the same rules (Blender
scenes SC-UP-10: ``remove_scene_folder``, ``remove_scene_file``).

The path is built from the real ``MEDIA_ROOT`` and the given names and is
never resolved.  Before anything is removed:

- every name must be one plain path component (no separator, drive, ``.``
  or ``..``, and no trailing dot or space, which Windows drops);
- the storage folder (the first name) must resolve to a folder below
  ``MEDIA_ROOT``, and the target's parent must resolve to exactly that
  folder joined with the names in between, so no link on the way can send
  the removal somewhere else;
- the target itself is checked with ``lstat`` / ``isjunction``: a symbolic
  link or junction is removed as a link only (``os.unlink``, else
  ``os.rmdir``), never what it points to.

A real folder is removed by its unresolved path with ``shutil.rmtree``,
whose ``onexc`` logs each failure at WARNING and carries on.  A missing
target is not an error.  A refused path raises ``ValueError``; the caller
logs it.

Remaining race: the checks and the removal are separate steps.  On Windows
``rmtree`` works by path (``shutil.rmtree.avoids_symlink_attacks`` is
False), so a subfolder swapped for a junction during the walk can be
followed, and the folders on the way are looked up again after the check.
Both need local write access to ``MEDIA_ROOT``, the same condition as
#393; the media folder is written only by the manager.
"""

import logging
import os
import shutil
import stat
import uuid

from django.conf import settings

logger = logging.getLogger(__name__)

_NOT_IN_NAME = ('/', '\\', ':', '\0')


def _plain(name):
    text = str(name)
    # Windows drops trailing dots and spaces, so '...', '. ' or '.. ' would name the parent.
    if not text or text != text.rstrip('. ') or any(char in text for char in _NOT_IN_NAME):
        raise ValueError(f"Not a plain file or folder name: {text!r}")
    return text


def _checked(names, root_setting='MEDIA_ROOT'):
    """The unresolved absolute path of ``names`` under the real root (``MEDIA_ROOT``), or ``ValueError``."""
    names = [_plain(name) for name in names]
    if not names:
        raise ValueError("No name given.")
    root = os.path.realpath(getattr(settings, root_setting))
    path = os.path.join(root, *names)
    if len(names) == 1:
        expected_parent = root
    else:
        store = os.path.realpath(os.path.join(root, names[0]))
        if store == root or os.path.commonpath([root, store]) != root:
            raise ValueError(f"Storage folder {names[0]!r} does not resolve to a folder below {root_setting}.")
        expected_parent = os.path.join(store, *names[1:-1])
    # normcase: a name whose letter case differs from the disk is no link on a case-insensitive file system.
    if os.path.normcase(os.path.realpath(os.path.dirname(path))) != os.path.normcase(expected_parent):
        raise ValueError(f"The folder holding {'/'.join(names)!r} resolves elsewhere (a link on the way).")
    return path


def _is_link(path, status):
    return stat.S_ISLNK(status.st_mode) or os.path.isjunction(path)


def _remove_link(path, shown):
    """Remove a link itself (a directory link on Windows needs ``rmdir``, which never follows it)."""
    try:
        try:
            os.unlink(path)
        except OSError:
            os.rmdir(path)
    except OSError as exc:
        logger.warning("Could not remove the link %s: %s", shown, exc.__class__.__name__)
        return False
    logger.info("Removed the link %s itself, not what it points to.", shown)
    return True


def _lstat(path, shown):
    """``(status, gone)``: the target's own status, or ``(None, True)`` when it is missing."""
    try:
        return os.lstat(path), False
    except FileNotFoundError:
        return None, True
    except OSError as exc:
        logger.warning("Could not check %s: %s", shown, exc.__class__.__name__)
        return None, False


def _rmtree(path, shown, root_setting='MEDIA_ROOT'):
    root = os.path.realpath(getattr(settings, root_setting))

    def onexc(_func, failed, exc):
        try:
            where = os.path.relpath(failed, root).replace(os.sep, '/')
        except ValueError:
            where = shown
        logger.warning("Could not remove %s: %s", where, exc.__class__.__name__)

    try:
        shutil.rmtree(path, onexc=onexc)
    except OSError as exc:
        logger.warning("Could not remove %s: %s", shown, exc.__class__.__name__)
    return not os.path.lexists(path)


def _remove_folder(names, root_setting):
    path = _checked(names, root_setting)
    shown = '/'.join(str(name) for name in names)
    status, gone = _lstat(path, shown)
    if status is None:
        return gone
    if _is_link(path, status):
        return _remove_link(path, shown)
    if not stat.S_ISDIR(status.st_mode):
        logger.warning("Not removing %s: it is not a folder.", shown)
        return False
    return _rmtree(path, shown, root_setting)


def remove_folder(root_name, *parts):
    """Remove ``MEDIA_ROOT/<root_name>/<parts...>``; returns whether it is gone.

    A link or junction there is removed as a link only.  A file there (not a
    folder) is left and logged.

    Raises:
        ValueError: a name is not a plain name, or the path resolves outside
            its storage folder.
    """
    return _remove_folder((root_name, *parts), 'MEDIA_ROOT')


def remove_scene_folder(project_id):
    """Remove ``SCENE_ROOT/<project uuid>`` (Blender scenes SC-UP-10); returns whether it is gone.

    ``remove_folder``'s rules with ``SCENE_ROOT`` as the root: the parent's
    ``realpath`` must be the real ``SCENE_ROOT``, and a link or junction
    there is removed as a link only.

    Raises:
        ValueError: ``project_id`` is not a UUID.
    """
    return _remove_folder((str(uuid.UUID(str(project_id))),), 'SCENE_ROOT')


def media_path(name):
    """The unresolved absolute path of the storage name ``name`` (``/``-separated), checked as for removal.

    Used for a write target too (video-output VO-ENC-3: a finished video is
    moved there with ``os.replace``, which never follows a link at the target).

    Raises:
        ValueError: a name part is not a plain name, or the path resolves
            outside its storage folder.
    """
    return _checked(str(name).split('/'))


def remove_empty_folder(name):
    """Remove the folder ``name`` (a storage name, ``/``-separated) only if it is empty; returns whether it is gone.

    A link or junction, a file, or a folder that still holds anything is
    left (``os.rmdir`` never removes contents).

    Raises:
        ValueError: a name part is not a plain name, or the path resolves
            outside its storage folder.
    """
    names = str(name).split('/')
    path = _checked(names)
    status, gone = _lstat(path, '/'.join(names))
    if status is None:
        return gone
    if _is_link(path, status) or not stat.S_ISDIR(status.st_mode):
        return False
    try:
        os.rmdir(path)
    except OSError:
        return False
    return True


def remove_file(name, root_setting='MEDIA_ROOT'):
    """Remove the stored file ``name`` (a storage name, ``/``-separated); returns whether it is gone.

    A link or junction there is removed as a link only.  A real folder there
    is left and logged.

    Raises:
        ValueError: a name part is not a plain name, or the path resolves
            outside its storage folder.
    """
    names = str(name).split('/')
    path = _checked(names, root_setting)
    shown = '/'.join(names)
    status, gone = _lstat(path, shown)
    if status is None:
        return gone
    if _is_link(path, status):
        return _remove_link(path, shown)
    if stat.S_ISDIR(status.st_mode):
        logger.warning("Not removing %s: it is a folder.", shown)
        return False
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.warning("Could not remove %s: %s", shown, exc.__class__.__name__)
        return False
    return True


def remove_scene_file(name):
    """Remove the scene file ``name`` (a ``SceneStorage`` name, ``<project uuid>/<file>``) under ``SCENE_ROOT``.

    ``remove_file``'s rules with ``SCENE_ROOT`` as the root (Blender scenes
    SC-UP-10); returns whether it is gone.

    Raises:
        ValueError: a name part is not a plain name, or the path resolves
            outside its project folder.
    """
    return remove_file(name, 'SCENE_ROOT')

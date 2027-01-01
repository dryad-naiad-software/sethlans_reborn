# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The start sweep of the media folder (video-output VO-DEL-6, #224 item 2).

:func:`sweep_at_start` is a step of ``video_startup.on_server_start`` and
runs before the build queue accepts work and before the listeners take
requests, in the one serving process, so no build or upload of this
process is in flight.  Steps:

1. remove ``.video-build/`` whole (VO-ENC-7);
2. :func:`media_is_ours`, once: the marker ``MEDIA_ROOT/.sethlans-media``
   must be a regular file holding this manager's
   ``ManagerSettings.manager_id`` and the database must hold a Project
   row; otherwise steps 3-5 are skipped at this start.  A missing marker
   is written (and steps 3-5 still skipped) only when no child of
   ``assets/`` or ``sequences/`` is a canonical UUID the database does not
   know; else a WARNING asks for the marker to be made by hand, so a new or
   restored database never claims an older media folder (security N1);
3. remove the folders of deleted projects (:mod:`.media_sweep_folders`);
4. remove the orphan files of live projects (:mod:`.media_sweep_files`);
4a. the scene folders of deleted projects and the orphan scene files of
   live projects under ``SCENE_ROOT`` (Blender scenes SC-UP-10,
   :mod:`.media_sweep_scenes`);
5. ``sequence_delete.remove_orphan_folders`` (version folders whose
   submission was deleted).

Steps 3-5 remove only what is more than ``media_sweep_age.KEEP_UNKNOWN_DAYS``
old, so an older copy of the database put back does not cost the newer files
(#927); one WARNING counts what is kept for that reason.

Whatever step 2 decided, ``FILE_UPLOAD_TEMP_DIR`` is created and emptied
(SC-UP-2, SC-UP-10): no upload of this process is in flight yet.

Steps 3-5 share a time budget of :data:`SWEEP_SECONDS`: once it is spent,
the entries not yet looked at are left for the next start (the launcher
waits 180 s for the manager's health answer).  Every removal goes through
:mod:`.media_remove` and is logged at INFO with its path relative to
``MEDIA_ROOT``; one summary line ends the sweep, with how many entries were
left.  Each step logs and swallows its own failure, so the next still runs.
"""

import logging
import os
import stat

from django.conf import settings

from . import media_sweep_files, media_sweep_folders, media_sweep_scenes
from .media_sweep_age import KEEP_UNKNOWN_DAYS, SweepBudget

logger = logging.getLogger(__name__)

MARKER = '.sethlans-media'
# Steps 3-5 together; what is not reached is left for the next start (concurrency review N1).
SWEEP_SECONDS = 60
# POSIX: never follow a link at the marker's name, never block on a FIFO there.
_READ_FLAGS = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)


class NotAMarker(Exception):
    """The marker's name holds something other than a regular file (a link, folder, FIFO, ...)."""


def _guarded(name, function, *args):
    try:
        return function(*args)
    except Exception:  # noqa: BLE001 -- one step must not stop the sweep or the server start
        logger.exception("Start sweep: %s failed.", name)
        return None


def _remove_build_root():
    from .. import video_build_files
    return video_build_files.remove_build_root()


def _manager_id():
    from ..models import ManagerSettings
    return ManagerSettings.objects.filter(pk=1).values_list('manager_id', flat=True).first()


def _write_marker(path, manager_id):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'x', encoding='utf-8') as handle:  # 'x': never through a link left at that name
        handle.write(manager_id)


def _is_regular(path, status):
    return stat.S_ISREG(status.st_mode) and not os.path.isjunction(path)


def _read_marker(path):
    """The marker's text; ``None`` when it is missing.

    Raises:
        NotAMarker: the name holds a link, folder or other non-regular file.
        OSError, UnicodeError: it cannot be read.
    """
    try:
        status = os.lstat(path)
    except FileNotFoundError:
        return None
    if not _is_regular(path, status):
        raise NotAMarker
    descriptor = os.open(path, _READ_FLAGS)
    with os.fdopen(descriptor, 'rb') as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise NotAMarker
        return handle.read(256).decode('utf-8').strip()


def _claim(root, path, manager_id):
    """A missing marker: write it unless the folder holds project folders the database does not know."""
    unknown = media_sweep_folders.unknown_project_folders(root)
    if unknown:
        logger.warning("Not claiming the media folder: it holds %s project folders this database does not know; "
                       "create %s by hand, holding %s, to allow the sweep.", unknown, MARKER, manager_id)
        return
    try:
        _write_marker(path, manager_id)
    except OSError as exc:
        logger.warning("Could not write the media folder marker %s: %s", MARKER, exc.__class__.__name__)
        return
    logger.info("Media folder marker %s written for manager %s; the sweep of deleted projects' "
                "files starts at the next server start.", MARKER, manager_id)


def media_is_ours(root):
    """Step 2: whether steps 3-5 may run on ``root`` (the real ``MEDIA_ROOT``) at this start."""
    manager_id = _manager_id()
    if not manager_id:
        logger.warning("Not sweeping the media folder: this manager has no id yet.")
        return False
    path = os.path.join(root, MARKER)
    try:
        found = _read_marker(path)
    except NotAMarker:
        logger.warning("Not sweeping the media folder: its marker %s is not a regular file.", MARKER)
        return False
    except (OSError, UnicodeError) as exc:
        logger.warning("Not sweeping the media folder: its marker %s cannot be read (%s).",
                       MARKER, exc.__class__.__name__)
        return False
    if found is None:
        _claim(root, path, manager_id)
        return False
    if found != manager_id:
        logger.warning("Not sweeping the media folder: its marker names manager %s, this manager is %s.",
                       found, manager_id)
        return False
    from ..models import Project
    if not Project.objects.exists():
        logger.info("Not sweeping the media folder: the database has no project.")
        return False
    return True


def _sweep_projects(root, budget):
    """Steps 3-4a within ``budget``; ``(folders removed, files removed)``."""
    folders, live = media_sweep_folders.remove_deleted_projects(root, budget)
    files = _guarded("removing orphan files", media_sweep_files.remove_orphan_files, root, live, budget) or 0
    scene_folders, scene_files = _guarded(
        "sweeping the scene folder", media_sweep_scenes.sweep_scenes, budget) or (0, 0)
    return folders + scene_folders, files + scene_files


def _warn_about_kept(folders, files):
    """#927: one line when unknown entries were too young to go, none when there were none."""
    if folders or files:
        logger.warning("Start sweep: %s folders and %s files are not known to this database; each is kept until it is "
                       "%s days old. They are left from interrupted work or were in use when they were "
                       "deleted, or an older copy of the database was put back.", folders, files, KEEP_UNKNOWN_DAYS)


def _sweep_owned(root):
    """Steps 3-5; ``(folders, files, versions, left)``."""
    from . import sequence_delete
    budget = SweepBudget(SWEEP_SECONDS)
    folders, files = _guarded("sweeping deleted projects", _sweep_projects, root, budget) or (0, 0)
    versions = _guarded("removing the files of deleted versions", sequence_delete.remove_orphan_folders, budget)
    _warn_about_kept(len(budget.kept_folders), budget.kept_files)
    return folders, files, versions, budget.left


def sweep_at_start():
    """VO-DEL-6: steps 1-5.

    Returns:
        ``{'build_root': bool, 'folders': n, 'files': n, 'versions': n, 'left': n}``; ``left`` counts
        the entries the time budget did not reach (folders of deleted projects, live project folders
        and version folders), all 0 when steps 3-5 were skipped.
    """
    root = os.path.realpath(settings.MEDIA_ROOT)
    _guarded("emptying the upload folder", media_sweep_scenes.empty_upload_folder)
    build_root = _guarded("removing the video build folder", _remove_build_root)
    ours = _guarded("checking the media folder marker", media_is_ours, root)
    folders, files, versions, left = _sweep_owned(root) if ours else (0, 0, 0, 0)
    logger.info("Start sweep done: build folder %s, %s folders of deleted projects and %s orphan files "
                "removed, %s deleted versions' folders removed, %s entries left for the next start.",
                'cleared' if build_root else 'not cleared', folders, files, versions, left)
    return {'build_root': build_root, 'folders': folders, 'files': files, 'versions': versions, 'left': left}

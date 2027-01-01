# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The start sweep's scene steps (Blender scenes SC-UP-10, after video-output
VO-DEL-6 step 4), and the upload folder.

Run only when the media marker step allowed steps 3-4, within the same
:class:`~.media_sweep_age.SweepBudget`:

* :func:`remove_deleted_scene_folders`: a direct child of ``SCENE_ROOT``
  whose name is a canonical UUID of no Project and that is old with
  everything in it (``media_sweep_age``, #927) is checked once more with
  ``Project.objects.filter(pk=name).exists()`` and removed with
  ``media_remove.remove_scene_folder`` (a link is removed as a link only);
* :func:`remove_orphan_scene_files`: in each live project's
  ``SCENE_ROOT/<uuid>/``, a file or link entry that no ``Asset.blend_file``
  names (``SceneStorage`` names, forward slashes) and whose ``lstat`` mtime
  is old is removed with ``media_remove.remove_scene_file``; a young one is
  counted as kept.
  The walk never descends into a link or junction, nor into a project
  folder that is one.

Always, whatever the marker step decided: :func:`empty_upload_folder`
creates ``FILE_UPLOAD_TEMP_DIR`` and empties it. It runs before the
listeners take requests, so no upload of this process is in flight. It
never follows a link: a link inside is removed as a link, and a link in
place of the folder itself is removed and a real folder made.
"""
import logging
import os
import shutil
import stat
import time

from django.conf import settings

from . import media_remove
from .media_sweep_age import is_old, may_remove_folder
from .media_sweep_files import _key
from .media_sweep_folders import is_canonical_uuid

logger = logging.getLogger(__name__)


def _is_link(path, status):
    return stat.S_ISLNK(status.st_mode) or os.path.isjunction(path)


def _children(root):
    """``[(name, lstat)]`` of the real ``root``'s direct children; ``[]`` when it is missing."""
    children = []
    try:
        with os.scandir(root) as entries:
            for entry in entries:
                try:
                    children.append((entry.name, entry.stat(follow_symlinks=False)))
                except OSError as exc:
                    logger.warning("Could not check scene folder %s: %s", entry.name, exc.__class__.__name__)
    except FileNotFoundError:
        return []
    return sorted(children)


def _remove_folder(name):
    from ..models import Project
    if Project.objects.filter(pk=name).exists():  # created since the ids were read
        return False
    try:
        gone = media_remove.remove_scene_folder(name)
    except ValueError as exc:
        logger.warning("Not removing scene folder %s: %s", name, exc)
        return False
    if gone:
        logger.info("Start sweep removed scene folder %s (deleted project).", name)
    return gone


def remove_deleted_scene_folders(budget):
    """Remove the scene folders of deleted projects; returns ``(removed, live [(name, lstat)])``."""
    from ..models import Project
    root = os.path.realpath(settings.SCENE_ROOT)
    children = _children(root)
    project_ids = {str(pk) for pk in Project.objects.values_list('pk', flat=True)}
    now, removed, live = time.time(), 0, []
    for name, status in children:
        if not is_canonical_uuid(name):
            continue
        if name in project_ids:
            live.append((name, status))
        elif (may_remove_folder(os.path.join(root, name), f'scenes/{name}', status, now, budget)
                and _remove_folder(name)):
            removed += 1
    return removed, live


def _referenced():
    from ..models import Asset
    names = Asset.objects.order_by().exclude(blend_file='').values_list('blend_file', flat=True)
    return {_key(name) for name in names.iterator()}


def _candidates(root, project):
    """``(name, lstat)`` of each file or link entry below ``<project>``, links never entered."""
    pending = [project]
    while pending:
        folder = pending.pop()
        try:
            with os.scandir(os.path.join(root, *folder.split('/'))) as entries:
                listed = list(entries)
        except OSError as exc:
            logger.warning("Could not list scene folder %s: %s", folder, exc.__class__.__name__)
            continue
        for entry in listed:
            name = f'{folder}/{entry.name}'
            try:
                linked = entry.is_symlink() or entry.is_junction()
                if not linked and entry.is_dir(follow_symlinks=False):
                    pending.append(name)
                elif linked or entry.is_file(follow_symlinks=False):
                    yield name, entry.stat(follow_symlinks=False)
            except OSError as exc:
                logger.warning("Could not check scene file %s: %s", name, exc.__class__.__name__)


def _remove_file(name):
    try:
        gone = media_remove.remove_scene_file(name)
    except ValueError as exc:
        logger.warning("Not removing scene file %s: %s", name, exc)
        return False
    if gone:
        logger.info("Start sweep removed scene file %s (no asset refers to it).", name)
    return gone


def _sweep_project(root, project, referenced, budget, now):
    removed = 0
    for name, status in _candidates(root, project):
        if _key(name) in referenced:
            continue
        if not is_old(status, now):
            budget.kept_files += 1
            continue
        if budget.spent():
            return removed, False
        if _remove_file(name):
            removed += 1
    return removed, True


def remove_orphan_scene_files(live, budget):
    """Remove old unreferenced files in the live projects' scene folders; returns how many."""
    if not live:
        return 0
    root = os.path.realpath(settings.SCENE_ROOT)
    referenced, now, removed = _referenced(), time.time(), 0
    for index, (project, status) in enumerate(live):
        if _is_link(os.path.join(root, project), status) or not stat.S_ISDIR(status.st_mode):
            logger.warning("Not sweeping scene folder %s: it is a link or not a folder.", project)
            continue
        gone, finished = _sweep_project(root, project, referenced, budget, now)
        removed += gone
        if not finished:
            budget.skip(len(live) - index)
            break
    return removed


def sweep_scenes(budget):
    """SC-UP-10 steps after VO-DEL-6 step 4; returns ``(folders removed, files removed)``."""
    folders, live = remove_deleted_scene_folders(budget)
    return folders, remove_orphan_scene_files(live, budget)


def _clear_entry(path):
    status = os.lstat(path)
    if _is_link(path, status):
        try:
            os.unlink(path)
        except OSError:
            os.rmdir(path)
    elif stat.S_ISDIR(status.st_mode):
        shutil.rmtree(path)
    else:
        os.unlink(path)


def empty_upload_folder():
    """Create ``FILE_UPLOAD_TEMP_DIR`` and remove everything in it; returns how many entries went."""
    folder = settings.FILE_UPLOAD_TEMP_DIR
    if not folder:
        return 0
    if os.path.lexists(folder) and _is_link(folder, os.lstat(folder)):
        logger.warning("The upload folder was a link; removing the link and making a real folder.")
        _clear_entry(folder)
    os.makedirs(folder, exist_ok=True)
    removed = 0
    for name in os.listdir(folder):
        try:
            _clear_entry(os.path.join(folder, name))
            removed += 1
        except OSError as exc:
            logger.warning("Could not remove upload leftover %s: %s", name, exc.__class__.__name__)
    return removed

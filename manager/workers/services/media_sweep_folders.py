# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Start sweep step 3 (video-output VO-DEL-6): the folders of deleted projects.

The direct children of ``MEDIA_ROOT/assets/`` and ``MEDIA_ROOT/sequences/``
are listed first (``os.scandir``), then the Project ids are read, so a
project created during the listing is never mistaken for a deleted one.  A
child whose name is a canonical UUID (``str(uuid.UUID(name)) == name``),
that matches no Project id and that is old with everything in it
(``media_sweep_age.may_remove_folder``, #927) is checked once more with
``Project.objects.filter(pk=name).exists()`` just before it is removed
through ``media_remove`` (a link entry is removed as a link only).  Other names (the old 8-character
folders, stray files) are left alone and listed once at INFO.  A storage
folder (``assets`` or ``sequences``) that is itself a link or junction is
not listed at all.

Steps 3-5 share one :class:`~.media_sweep_age.SweepBudget` (``media_sweep.SWEEP_SECONDS``):
once it is spent, each entry not yet looked at is counted in
``budget.left`` and left for the next start, so a large media folder never
holds the server start past the launcher's health wait.
:func:`unknown_project_folders` counts the canonical-UUID folders no
Project row names; ``media_sweep`` writes a missing marker only when there
are none (security review N1).
"""

import logging
import os
import stat
import time
import uuid

from . import media_remove
from .media_sweep_age import may_remove_folder

logger = logging.getLogger(__name__)

ROOT_NAMES = ('assets', 'sequences')


def is_canonical_uuid(name):
    try:
        return str(uuid.UUID(name)) == name
    except ValueError:
        return False


def _is_link(path, status):
    return stat.S_ISLNK(status.st_mode) or os.path.isjunction(path)


def _children(root, root_name):
    """``[(name, lstat)]`` of ``root/root_name``'s direct children; ``[]`` when it is missing or a link."""
    folder = os.path.join(root, root_name)
    try:
        status = os.lstat(folder)
    except FileNotFoundError:
        return []
    if _is_link(folder, status) or not stat.S_ISDIR(status.st_mode):
        logger.warning("Not sweeping %s: it is a link or not a folder.", root_name)
        return []
    children = []
    with os.scandir(folder) as entries:
        for entry in entries:
            try:
                children.append((entry.name, entry.stat(follow_symlinks=False)))
            except OSError as exc:
                logger.warning("Could not check %s/%s: %s", root_name, entry.name, exc.__class__.__name__)
    return sorted(children)


def _remove(root_name, name):
    from ..models import Project
    if Project.objects.filter(pk=name).exists():  # created since the ids were read
        return False
    try:
        gone = media_remove.remove_folder(root_name, name)
    except ValueError as exc:
        logger.warning("Not removing %s/%s: %s", root_name, name, exc)
        return False
    if gone:
        logger.info("Start sweep removed %s/%s (deleted project).", root_name, name)
    return gone


def _project_ids():
    from ..models import Project
    return {str(pk) for pk in Project.objects.values_list('pk', flat=True)}


def unknown_project_folders(root):
    """How many children of ``assets/`` and ``sequences/`` are canonical UUIDs that no Project row names."""
    listed = [name for root_name in ROOT_NAMES for name, _status in _children(root, root_name)]
    project_ids = _project_ids()
    return sum(1 for name in listed if is_canonical_uuid(name) and name not in project_ids)


def _sweep_root(root, root_name, children, project_ids, budget):
    """Step 3 in one storage folder; ``(removed, live children)``."""
    now = time.time()
    removed, live = 0, []
    for name, status in children:
        if not is_canonical_uuid(name):
            continue
        if name in project_ids:
            live.append((name, status))
        elif (may_remove_folder(os.path.join(root, root_name, name), f'{root_name}/{name}', status, now, budget)
                and _remove(root_name, name)):
            removed += 1
    return removed, live


def remove_deleted_projects(root, budget):
    """Step 3 on ``root`` (the real ``MEDIA_ROOT``) within ``budget``; returns ``(removed, live)``.

    ``live`` lists the ``assets/`` children named by a live project's id,
    as ``(name, lstat)``, for step 4.
    """
    listed = {root_name: _children(root, root_name) for root_name in ROOT_NAMES}
    project_ids = _project_ids()
    removed, live = 0, []
    for root_name, children in listed.items():
        others = [name for name, _status in children if not is_canonical_uuid(name)]
        if others:
            logger.info("Start sweep leaves %s in %s alone (not a project id).", ', '.join(others), root_name)
        gone, alive = _sweep_root(root, root_name, children, project_ids, budget)
        removed += gone
        if root_name == 'assets':
            live = alive
    return removed, live

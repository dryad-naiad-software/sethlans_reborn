# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Start sweep step 4 (video-output VO-DEL-6, #224 item 2): orphan files in
live projects' folders.

Each live project's ``assets/<uuid>/`` is walked with ``os.scandir``,
never descending into an entry for which ``is_symlink()`` or
``is_junction()`` is true (nor into the project folder when it is a link
itself).  A regular file or a link entry whose path relative to
``MEDIA_ROOT``, written with forward slashes, is not in the referenced set
and whose ``lstat`` mtime is old (``media_sweep_age``, #927) is removed
through ``media_remove.remove_file`` (a link is removed as a link only); a
young one is counted as kept.
``manifest.txt`` at the project folder's root is exempt.

The referenced set holds every non-empty value of every ``FileField``
(``ImageField`` included) of every installed model under ``assets`` (one
query per model, ``_base_manager`` without ordering), normalised the same
way.  Both sides are compared in Unicode NFC (a name stored composed and
listed decomposed, as macOS may list it, is the same name) and through
``os.path.normcase``, which folds letter case on Windows only: there a
referenced file is never taken for an orphan because of letter case; on a
case-insensitive macOS volume a stored name whose case differs from the
disk would be.  ``Asset.archive_path`` and ``overlay_path`` are
share-relative text fields, not media names.

The walk checks the shared :class:`~.media_sweep_age.SweepBudget`
before each file; once it is spent, the project folder being walked and
every one after it count as left for the next start.
"""

import functools
import logging
import operator
import os
import stat
import time
import unicodedata

from django.apps import apps
from django.db import models
from django.db.models import Q

from . import media_remove
from .media_sweep_age import is_old

logger = logging.getLogger(__name__)

MANIFEST = 'manifest.txt'


def _key(name):
    return os.path.normcase(unicodedata.normalize('NFC', name.replace('\\', '/')))


def _file_fields(model):
    return [field.name for field in model._meta.get_fields() if isinstance(field, models.FileField)]


def referenced_names():
    """The normalised names of every stored file under ``assets`` (every ``FileField`` of every model)."""
    names = set()
    for model in apps.get_models():
        fields = [] if model._meta.proxy else _file_fields(model)
        if not fields:
            continue
        under_assets = functools.reduce(operator.or_, (Q(**{f'{name}__startswith': 'assets'}) for name in fields))
        rows = model._base_manager.order_by().filter(under_assets).values_list(*fields)
        names.update(_key(value) for row in rows.iterator() for value in row if value)
    return names


def _is_link(entry):
    return entry.is_symlink() or entry.is_junction()


def _candidates(root, project):
    """``(relative name, lstat)`` of each file or link entry below ``assets/<project>``, links never entered."""
    pending = [f'assets/{project}']
    while pending:
        folder = pending.pop()
        try:
            with os.scandir(os.path.join(root, *folder.split('/'))) as entries:
                listed = list(entries)
        except OSError as exc:
            logger.warning("Could not list %s: %s", folder, exc.__class__.__name__)
            continue
        for entry in listed:
            name = f'{folder}/{entry.name}'
            try:
                linked = _is_link(entry)
                if not linked and entry.is_dir(follow_symlinks=False):
                    pending.append(name)
                elif linked or entry.is_file(follow_symlinks=False):
                    yield name, entry.stat(follow_symlinks=False)
            except OSError as exc:
                logger.warning("Could not check %s: %s", name, exc.__class__.__name__)


def _remove(name):
    try:
        gone = media_remove.remove_file(name)
    except ValueError as exc:
        logger.warning("Not removing %s: %s", name, exc)
        return False
    if gone:
        logger.info("Start sweep removed %s (no record refers to it).", name)
    return gone


def _sweep_project(root, project, referenced, budget):
    """Remove the old unreferenced files of ``assets/<project>``; ``(removed, finished)``."""
    manifest = f'assets/{project}/{MANIFEST}'
    now = time.time()
    removed = 0
    for name, file_status in _candidates(root, project):
        if name == manifest or _key(name) in referenced:
            continue
        if not is_old(file_status, now):
            budget.kept_files += 1
            continue
        if budget.spent():
            return removed, False
        if _remove(name):
            removed += 1
    return removed, True


def remove_orphan_files(root, live, budget):
    """Step 4 on ``root`` (the real ``MEDIA_ROOT``) for ``live`` ``[(project folder name, lstat)]``; returns how many.

    Once ``budget`` is spent, the folder being walked and the ones after it
    are counted in ``budget.left`` and not walked further.
    """
    if not live:
        return 0
    referenced = referenced_names()
    removed = 0
    for index, (project, status) in enumerate(live):
        if (stat.S_ISLNK(status.st_mode) or os.path.isjunction(os.path.join(root, 'assets', project))
                or not stat.S_ISDIR(status.st_mode)):
            logger.warning("Not sweeping assets/%s: it is a link or not a folder.", project)
            continue
        gone, finished = _sweep_project(root, project, referenced, budget)
        removed += gone
        if not finished:
            budget.skip(len(live) - index)
            break
    return removed

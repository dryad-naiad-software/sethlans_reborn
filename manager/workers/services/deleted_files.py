# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The files of deleted renders go with their rows (#929).

:func:`remove_with_rows` is called in the delete's transaction, under its row
locks and before the rows go.  It reads the stored names of the jobs, tiled
jobs, frames, animations and videos, and removes the files once the delete is
committed; a rolled-back delete keeps them.

* **Large animations.** The names are kept in compressed batches, a few MB for
  100,000 frames.  (MySQL and MariaDB hold the whole query result in memory
  while it is read.)  Files are removed in the request for
  :data:`IN_REQUEST_SECONDS`; a thread removes the rest, or all of them after
  an error in the request.
* **Which folders.** ``assets/<uuid>/`` and ``sequences/<uuid>/`` of any
  project. No row leaves its project now (#930); one that was moved earlier
  has files under its former project.
* **What stays.** A file that another row still names (asked per batch), a name
  outside those folders, and a file that cannot be removed now.  :mod:`.media_remove` checks each path and removes a
  link only as a link.  The start sweep (:mod:`.media_sweep`) is the net for
  the last kind, and for a stop of the manager before the thread has ended.
* **Uploads and assemblies** that end at the same moment store their file
  first and remove it themselves when their row is gone.

The large pictures (:mod:`.large_picture_cache`) are not keyed by row; that
cache drops what is not used.
"""

import functools
import itertools
import logging
import operator
import re
import threading
import time
import zlib

from django.db import connections, models, transaction
from django.db.models import Q

from ..models import (
    Animation, AnimationFrame, AnimationVideo, Job, SequenceFrame, SequenceShot, SequenceSubmission, TiledJob,
)
from . import media_remove
from .media_sweep_age import KEEP_UNKNOWN_DAYS

logger = logging.getLogger(__name__)

IN_REQUEST_SECONDS = 2
_BATCH = 500
# Every model with files under ``assets/`` and ``sequences/``.
MODELS = (Job, TiledJob, AnimationFrame, Animation, AnimationVideo, SequenceFrame, SequenceShot, SequenceSubmission)
_HEX = '[0-9a-f]'
_PROJECT_FILE = re.compile(f'(assets|sequences)/{_HEX}{{8}}(-{_HEX}{{4}}){{3}}-{_HEX}{{12}}/.')


def _file_fields(model):
    return [field.name for field in model._meta.concrete_fields if isinstance(field, models.FileField)]


def _names(querysets):
    for queryset in querysets:
        rows = queryset.order_by().values_list(*_file_fields(queryset.model))
        for name in itertools.chain.from_iterable(rows.iterator(chunk_size=2000)):
            if name and _PROJECT_FILE.match(name):
                yield name


def _still_named(names):
    """Those of ``names`` that a row still names."""
    found = set()
    for model in MODELS:
        fields = _file_fields(model)
        named = functools.reduce(operator.or_, (Q(**{f'{field}__in': names}) for field in fields))
        rows = model.objects.filter(named).order_by().values_list(*fields)
        found.update(itertools.chain.from_iterable(rows))
    return found.intersection(names)


class _Removal:
    """The files of one delete; :meth:`run` goes on where the last call ended."""

    def __init__(self, names, empty_folders):
        self._batches = [zlib.compress('\0'.join(batch).encode('utf-8', 'surrogatepass'))
                         for batch in itertools.batched(names, _BATCH)]
        self._empty_folders = empty_folders
        self._folders = set()
        self._left = 0

    def __bool__(self):
        return bool(self._batches)

    def _remove(self, name):
        try:
            gone = media_remove.remove_file(name)
        except ValueError as exc:
            logger.warning("Not removing %s of a deleted render: %s", name, exc)
            return  # the start sweep does not take it either
        if not gone:
            self._left += 1
        elif self._empty_folders:
            self._note_folders(name)

    def _note_folders(self, name):
        """The folders of the file ``name`` below its project's ``outputs/``."""
        folders = name.split('/')[:-1]
        if folders[2:3] == ['outputs']:
            self._folders.update('/'.join(folders[:depth]) for depth in range(4, len(folders) + 1))

    def _finish(self):
        for folder in sorted(self._folders, key=len, reverse=True):  # a folder before the one it is in
            try:
                media_remove.remove_empty_folder(folder)
            except ValueError as exc:
                logger.warning("Not removing the folder %s of a deleted render: %s", folder, exc)
        if self._left:
            logger.warning("%s files of deleted renders could not be removed (reasons logged above); a server start "
                           "removes each once it is %s days old.", self._left, KEEP_UNKNOWN_DAYS)

    def run(self, seconds=None):
        """Remove the files, for ``seconds`` at most; whether all batches are done."""
        end = None if seconds is None else time.monotonic() + seconds
        while self._batches:
            if end is not None and time.monotonic() >= end:
                return False
            names = zlib.decompress(self._batches[-1]).decode('utf-8', 'surrogatepass').split('\0')
            kept = _still_named(names)
            for name in names:
                if name not in kept:
                    self._remove(name)
            self._batches.pop()  # only now: after an error the next call takes the batch again
        self._finish()
        return True

    def run_in_thread(self):
        try:
            self.run()
        except Exception:
            logger.exception("Removing the files of deleted renders ended early; the start sweep removes the rest.")
        finally:
            connections.close_all()

    def after_commit(self):
        try:
            done = self.run(IN_REQUEST_SECONDS)
        except Exception:
            logger.exception("Removing the files of deleted renders failed in the request; a thread tries again.")
            done = False
        if not done:
            threading.Thread(target=self.run_in_thread, name='deleted-files', daemon=True).start()


def remove_with_rows(*querysets, empty_folders=True):
    """Remove the files that the rows of ``querysets`` name once the current transaction commits.

    Call it under the delete's locks, before the delete.

    Args:
        *querysets: Rows about to be deleted, of models in :data:`MODELS`; cascades are not followed.
        empty_folders: Also remove the render's folder under ``outputs/`` when that leaves it empty.  Not for one
            piece of a render that goes on: another piece may be writing there.
    """
    removal = _Removal(_names(querysets), empty_folders)
    if removal:
        transaction.on_commit(removal.after_commit, robust=True)


def remove_animations(animations, *others):
    """:func:`remove_with_rows` for ``animations`` with their frames and videos, and for the rows of ``others``."""
    remove_with_rows(animations, AnimationFrame.objects.filter(animation__in=animations),
                     AnimationVideo.objects.filter(animation__in=animations), *others)

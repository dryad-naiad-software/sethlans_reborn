# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Delete a version with its files (Unreal sequence rendering FR-SS-7).

One transaction: the version's Job rows are locked (``SELECT ... FOR
UPDATE``, ascending id), then the submission (``lock_parent``).  A job
still RENDERING, or a video or sound file still being built (an item
ASSEMBLING on the submission or one of its shots), refuses the delete with
409; otherwise the submission row is deleted, and its jobs, shots and
frames cascade.  The shared ``shots`` job and pilot are not the version's
and stay.  After commit the storage folder
``sequences/<project>/<submission>/`` is removed through
:mod:`.media_remove` (unresolved path, parent checked, a link removed as a
link only, #393) and the project manifest is refreshed, even when the
folder cannot be removed yet; such a folder is removed at a later server
start, once it is 30 days old (:func:`remove_orphan_folders`, #927).  A work-queue task
for a deleted version finds no row and does nothing.
"""

import logging
import os
import time

from django.db import transaction
from django.db.models import Q

from ..constants_video import VideoStatus
from ..models import Job, JobStatus, SequenceShot, SequenceSubmission
from ..models.upload_paths_sequence import checked_path, submission_dir
from ..parent_status import lock_parent, take_write_lock
from . import media_remove
from .media_sweep_age import KEEP_UNKNOWN_DAYS, may_remove_folder
from .row_locks import lock_own_rows
from .sequence_sound import RetryRefused

logger = logging.getLogger(__name__)

STILL_RENDERING = "A render of this version is still running."
STILL_BUILDING = "A video or sound file of this version is still being built."
_ITEMS = ('video_status', 'sound_status', 'sound_video_status')


def items_assembling():
    """The filter of a version or shot with a video or sound item ``ASSEMBLING`` (also the project delete's)."""
    query = Q()
    for field in _ITEMS:
        query |= Q(**{field: VideoStatus.ASSEMBLING})
    return query


def with_a_build(submission_ids):
    """The ids among ``submission_ids`` with a video or sound file being built: such a version is not deleted."""
    building = items_assembling()
    whole = SequenceSubmission.objects.filter(building, pk__in=submission_ids).order_by().values_list('pk', flat=True)
    shots = SequenceShot.objects.filter(building, submission__in=submission_ids).order_by().values_list(
        'submission_id', flat=True)
    return {*whole, *shots.distinct()}


def _storage():
    return SequenceSubmission._meta.get_field('video_file').storage


def _remove_folder(project_id, submission_id):
    """Remove the version's storage folder; returns whether it is gone.

    A path outside ``MEDIA_ROOT``, or one reached through a link, is refused
    and logged; a link or junction at the folder's place is removed as a
    link only, never what it points to (#393).  A folder that cannot be
    removed now (on Windows a file a zip download still has open) is logged
    and left for :func:`remove_orphan_folders` at a later start; a plain
    file in the folder's place is logged and left (the sweep lists folders only).
    """
    try:
        gone = media_remove.remove_folder(*submission_dir(project_id, submission_id).split('/'))
    except ValueError:
        logger.error("Not removing the files of sequence submission %s: "
                     "path outside MEDIA_ROOT or reached through a link.", submission_id)
        return False
    if not gone:
        logger.warning("Could not remove the storage of sequence submission %s (reason logged above); "
                       "a version folder left there is removed at a server start once it is %s days old, anything else stays.",
                       submission_id, KEEP_UNKNOWN_DAYS)
        return False
    logger.info("Removed the files of sequence submission %s.", submission_id)
    return True


def remove_folders(project_id, submission_ids):
    """After the commit of a scene's delete: the folders of its versions (#929)."""
    for submission_id in submission_ids:
        _remove_folder(project_id, submission_id)


def _after_delete(project_id, submission_id):
    try:
        _remove_folder(project_id, submission_id)
    finally:
        from .sequence_create import _update_manifest
        _update_manifest(project_id)


def _is_link(entry):
    return entry.is_symlink() or entry.is_junction()


def _version_ids(project_dir):
    """Ids of the version folders in ``project_dir``; a link entry is listed too (it is removed as a link)."""
    with os.scandir(project_dir) as entries:
        # ASCII digits only: ``str.isdigit`` also accepts characters such as '²' that ``int`` refuses.
        return [int(entry.name) for entry in entries
                if entry.name.isascii() and entry.name.isdigit()
                and (_is_link(entry) or entry.is_dir(follow_symlinks=False))]


def _orphans(root, kept_folders):
    """``(project folder name, submission id)`` of version folders under ``root`` with no submission row.

    A project folder that is a link or junction is never entered (#393), nor
    is an unknown project's folder that step 3 kept as a whole (#927).
    """
    found = []
    with os.scandir(root) as entries:
        projects = sorted(entries, key=lambda entry: entry.name)
    for entry in projects:
        if _is_link(entry):
            logger.warning("Not sweeping the sequence folder %s: it is a link.", entry.name)
            continue
        if not entry.is_dir(follow_symlinks=False) or f'sequences/{entry.name}' in kept_folders:
            continue
        ids = _version_ids(entry.path)
        alive = set(SequenceSubmission.objects.filter(pk__in=ids).values_list('pk', flat=True))
        found += [(entry.name, pk) for pk in sorted(set(ids) - alive)]
    return found


def _old_enough(root, project, pk, now, budget):
    path = os.path.join(root, project, str(pk))
    try:
        status = os.lstat(path)
    except OSError as exc:
        logger.warning("Could not check the version folder %s/%s: %s", project, pk, exc.__class__.__name__)
        return False
    return may_remove_folder(path, f'sequences/{project}/{pk}', status, now, budget)


def remove_orphan_folders(budget):
    """Server start (media sweep step 5): remove version folders whose submission was deleted; returns how many.

    Skipped when the database has no submission at all: a swapped or empty
    database must never wipe every version folder.  A folder goes only when
    it is old with everything in it (``media_sweep_age``, #927); each removal
    is logged with the folder's ids.  Once ``budget`` (a
    ``media_sweep_age.SweepBudget``) is spent, each old folder not yet removed
    is counted in ``budget.left`` and left for the next start.
    """
    try:
        root = checked_path(_storage(), 'sequences')
    except ValueError:
        return 0
    if not os.path.isdir(root):
        return 0
    if not SequenceSubmission.objects.exists():
        logger.info("Not sweeping sequence folders: the database has no sequence submission.")
        return 0
    now, removed = time.time(), 0
    for project, pk in _orphans(root, budget.kept_folders):
        if _old_enough(root, project, pk, now, budget) and _remove_folder(project, pk):
            removed += 1
            logger.info("Start sweep removed the folder of deleted sequence submission %s (project %s).", pk, project)
    return removed


def delete_submission(submission_id):
    """FR-SS-7 ``DELETE``: remove the version, its rows and (after commit) its files.

    Raises:
        SequenceSubmission.DoesNotExist: no such submission (404).
        RetryRefused: a job is RENDERING or an item is ASSEMBLING (409).
    """
    with transaction.atomic():
        take_write_lock(Job.objects.filter(sequence_submission_id=submission_id))
        states = list(lock_own_rows(Job.objects).filter(
            sequence_submission_id=submission_id).order_by('pk').values_list('status', flat=True))
        submission = lock_parent(SequenceSubmission, submission_id)
        if submission is None:
            raise SequenceSubmission.DoesNotExist
        if JobStatus.RENDERING in states:
            raise RetryRefused(409, STILL_RENDERING)
        if with_a_build([submission.pk]):
            raise RetryRefused(409, STILL_BUILDING)
        project_id = submission.project_id
        SequenceSubmission.objects.filter(pk=submission.pk).delete()
        transaction.on_commit(lambda: _after_delete(project_id, submission_id), robust=True)
    logger.info("Deleted sequence submission %s (%d jobs).", submission_id, len(states))

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One build task of the work queue (Unreal sequence rendering, FR-SV-7):
claim, build, record, advance.

1. **Claim**, under the submission lock: a compare-and-set of the item from
   PENDING to ASSEMBLING that writes the serving process's boot id to the
   row's ``assembly_boot``.  Nothing is claimed for a canceled version (its
   PENDING item goes back to null), when the boot id is empty (no serving
   process) or when the item's inputs are not DONE yet.  While this
   process's parts check still runs (FFmpeg's status unknown, issue #294),
   nothing is claimed either: the item stays PENDING and is queued again
   when the check ends (``parts_check_startup``).
2. **Build** outside any transaction (``video_sequence_build``: each ffmpeg
   run holds the assembly semaphore shared with the animation assembler),
   in a fresh build folder under ``MEDIA_ROOT/.video-build/`` that is always
   removed; the result is renamed into storage (video-output VO-ENC-5).
3. **Record**, under the submission lock: ASSEMBLING under this boot id ->
   DONE with the stored file.  When the row is gone or no longer ours, the
   new file is removed, but only while the file at that name is still the
   one this build moved there (same ``st_ino`` / ``st_dev``); a replaced
   file is removed after commit.
4. ``finally``: an item still ASSEMBLING under this boot id becomes ERROR
   (the :class:`BuildError` text, else the exception's class name; the
   details are logged), then ``sequence_assembly.advance`` marks and queues
   what became possible and refreshes the submission, so ASSEMBLING always
   ends in a final state.  These writes and the result write are retried on
   SQLite lock errors (``run_with_lock_retry``), so a busy database does not
   leave the item ASSEMBLING until the next start.

Any other database error ends the task with nothing settled, and the queue
runs the key again after a pause (:func:`retry_task`, #899): an item still
ASSEMBLING under this boot id goes back to PENDING first, since tasks run one
at a time and so it is what the failed task left.  After the last try the
item becomes ERROR, and ``advance`` always follows, so neither a lost claim
nor a lost result leaves a version unfinished.

Manager shutdown (video-output VO-ENC-9) is not a failure: once
``video_ffmpeg.stop_all`` has run, nothing is claimed (the item stays
PENDING), and a build whose ffmpeg run was stopped (``FFmpegStopped``)
skips step 4, so its item stays ASSEMBLING under this boot id; the next
start resets it to PENDING and builds it again.

No Job row is ever locked here.  Writes are ``QuerySet.update()``.
"""

import logging

from django.db import transaction
from django.db.models import Q

from . import video_retry
from .constants_video import VideoStatus
from .models import SequenceShot, SequenceSubmission
from .parent_status import lock_parent
from .video_build_files import StoreError, is_same_file, new_build_folder, remove_build_folder
from .video_ffmpeg_run import FFmpegStopped, stopping
from .video_sequence_build import BuildError, build, storage

logger = logging.getLogger(__name__)

INTERRUPTED = "The build stopped before it finished."
ERROR_MAX = 1000


def _rows(submission_id, index):
    if index is None:
        return SequenceSubmission.objects.filter(pk=submission_id)
    return SequenceShot.objects.filter(submission_id=submission_id, index=index)


def claim(key, boot):
    """Step 1; returns whether this task now owns the item."""
    from .services.sequence_items import item_ready
    submission_id, index, item = key
    status = f'{item}_status'
    with transaction.atomic():
        submission = lock_parent(SequenceSubmission, submission_id)
        if submission is None or not boot:
            return False
        pending = _rows(submission_id, index).filter(**{status: VideoStatus.PENDING})
        if submission.cancel_requested:
            pending.update(**{status: None})
            return False
        if not item_ready(submission, index, item):
            return False
        return bool(pending.update(**{status: VideoStatus.ASSEMBLING, 'assembly_boot': boot}))


def _discard(name, identity=None):
    if identity is not None and not is_same_file(name, identity):
        logger.info("Not removing %s: it is no longer the file this build stored.", name)
        return
    try:
        storage().delete(name)
    except Exception:  # noqa: BLE001 -- a leftover file must not fail the task
        logger.exception("Could not remove built file %s.", name)


def record(key, boot, stored, identity=None):
    """Step 3; returns whether the item became DONE.  ``identity``: the moved file's ``(st_ino, st_dev)``."""
    submission_id, index, item = key
    with transaction.atomic(durable=True):
        if lock_parent(SequenceSubmission, submission_id) is None:
            transaction.on_commit(lambda: _discard(stored, identity), robust=True)
            return False
        ours = _rows(submission_id, index).filter(**{f'{item}_status': VideoStatus.ASSEMBLING, 'assembly_boot': boot})
        old = ours.values_list(f'{item}_file', flat=True).first()
        done = ours.update(**{f'{item}_status': VideoStatus.DONE, f'{item}_file': stored, f'{item}_error': ''})
        if not done:
            transaction.on_commit(lambda: _discard(stored, identity), robust=True)
        elif old and old != stored:
            transaction.on_commit(lambda: _discard(old), robust=True)
    return bool(done)


def fail_if_ours(key, boot, message):
    """Step 4: ASSEMBLING under ``boot`` -> ERROR with ``message``; returns whether it changed."""
    submission_id, index, item = key
    with transaction.atomic(durable=True):
        if lock_parent(SequenceSubmission, submission_id) is None:
            return False
        return bool(_rows(submission_id, index).filter(
            **{f'{item}_status': VideoStatus.ASSEMBLING, 'assembly_boot': boot},
        ).update(**{f'{item}_status': VideoStatus.ERROR, f'{item}_error': message[:ERROR_MAX]}))


def _build(key):
    try:
        name, temp = new_build_folder()
    except StoreError as exc:
        raise BuildError(str(exc)) from None
    try:
        return build(key, temp)
    finally:
        remove_build_folder(name)


def run_task(key, boot):
    """Claim, build and record the item ``key``; the queue's thread calls this."""
    from .services import parts_check
    from .services.worker_job_writes import run_with_lock_retry
    if parts_check.checks_in_progress():
        # Issue #294: FFmpeg's status is not known yet.  Leave the item
        # PENDING; parts_check_startup queues it again when the check ends.
        logger.info("Build %s waits for the parts check (FFmpeg).", key)
        return False
    if stopping():
        logger.info("Build %s not started: the manager is stopping.", key)
        return False
    if not claim(key, boot):
        return False
    message, stopped = INTERRUPTED, False
    try:
        stored, identity = _build(key)
        run_with_lock_retry(lambda: record(key, boot, stored, identity), key)
        message = ''
    except FFmpegStopped:
        stopped = True
        logger.info("Build %s stopped with the manager; the next start builds it again.", key)
    except video_retry.DATABASE_ERRORS:
        stopped = True  # the queue tries again (retry_task)
        raise
    except BuildError as exc:
        message = str(exc) or INTERRUPTED
        logger.warning("Build %s failed: %s", key, message)
    except Exception as exc:
        message = f"The build failed ({type(exc).__name__})."
        logger.exception("Build %s failed.", key)
    finally:
        if not stopped:
            _settle(key, boot, message)
    return not message


def _settle(key, boot, message):
    """Step 4."""
    from .services.sequence_assembly import advance
    from .services.worker_job_writes import run_with_lock_retry
    if message:
        run_with_lock_retry(lambda: fail_if_ours(key, boot, message), key)
    run_with_lock_retry(lambda: advance(key[0]), key)


def _write_unfinished(key, boot, fields):
    """Write ``fields`` to the item while it waits, or while a task of this process left it half done."""
    submission_id, index, item = key
    with transaction.atomic(durable=True):
        if lock_parent(SequenceSubmission, submission_id) is not None:
            _rows(submission_id, index).filter(
                Q(**{f'{item}_status': VideoStatus.PENDING})
                | Q(**{f'{item}_status': VideoStatus.ASSEMBLING, 'assembly_boot': boot})).update(**fields)


def retry_task(key, boot, last):
    """Run a task again that an error ended; ``last`` records the error instead of building once more (#899).

    ``advance`` always follows: the failed task may have ended between the item's result and it.
    """
    from .services.sequence_assembly import advance
    if stopping():
        return  # the next start resets the item
    status = f'{key[2]}_status'
    if last:
        _write_unfinished(key, boot, {status: VideoStatus.ERROR, f'{key[2]}_error': video_retry.GAVE_UP})
    else:
        _write_unfinished(key, boot, {status: VideoStatus.PENDING})
        run_task(key, boot)
    advance(key[0])

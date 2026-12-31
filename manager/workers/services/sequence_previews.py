# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The small preview picture of a finished sequence piece (#861).

A piece's last kept frame becomes the job's ``thumbnail``, in the size and format of a Blender render's.

* **When.** ``piece-result/`` puts the piece on the manager's build queue (``video_queue``) when it commits.
  The queue's one thread makes one picture at a time, between the sequence videos, so no request waits for it.
* **What.** PNG frames only.  EXR frames get no preview, and neither does a picture of more than
  :data:`MAX_PIXELS`.  A frame comes from a worker, so only the PNG reader is tried on it (#660).
* **Never a failure.** A missing or unreadable frame, or any other error, is one log line and no preview.
  A preview still waiting when the manager stops is not made later.
* **Where.** ``sequences/<project>/<version>/previews/<job id>.png``: the version's own folder, so it goes
  whenever the frames go, and ``/media/`` serves it to the project's owner and to admins.

The row is written only while the job is still DONE (a finished piece is never queued again).
"""

import logging

from django.db import transaction

from ..constants_sequence import FrameFormat
from ..image_utils import generate_thumbnail
from ..models import Job, JobStatus, Project, SequenceFrame, SequenceSubmission
from ..models.upload_paths_sequence import checked_path, preview_name, submission_dir
from ..renderers.unreal_settings import OUTPUT_FORMAT
from ..video_queue import PREVIEW, enqueue_on_commit
from . import media_remove
from .job_kind_rules import is_piece
from .lock_retry import run_with_lock_retry
from .sequence_frames import shot_index_for

logger = logging.getLogger(__name__)

# 8192 x 8192: at most about 530 MB of memory, with transparency (260 MB for 8K); one picture at a time.
MAX_PIXELS = 2 ** 26


def request_preview(job):
    """Queue the preview of the piece ``job`` for when the current transaction commits."""
    if job.render_settings.get(OUTPUT_FORMAT, FrameFormat.PNG) == FrameFormat.PNG:
        enqueue_on_commit([(PREVIEW, job.pk)])


def _storage():
    return Job._meta.get_field('thumbnail').storage


def _last_frame(job):
    """The stored last kept frame of ``job``, found by the shot its upload was filed under; ``None`` if gone."""
    row = SequenceFrame.objects.filter(
        shot__submission_id=job.sequence_submission_id, shot__index=shot_index_for(job, job.end_frame),
        frame_number=job.end_frame).first()
    return row.file if row else None


def _attach(job_pk, stored):
    """Point the job at the ``stored`` file; False when the job is gone or no longer DONE."""
    with transaction.atomic(durable=True):
        return bool(Job.objects.filter(pk=job_pk, status=JobStatus.DONE).update(thumbnail=stored))


def _store(job, project_id, content):
    storage = _storage()
    name = preview_name(project_id, job.sequence_submission_id, job.pk)
    checked_path(storage, name)
    stored = storage.save(name, content)
    attached = False
    try:
        attached = run_with_lock_retry(lambda: _attach(job.pk, stored), job.pk)
    finally:
        if not attached:
            storage.delete(stored)


def _remove_leftovers(project_id, submission_id):
    """The version was deleted meanwhile: remove what the open frame or the new file kept of its folder."""
    if SequenceSubmission.objects.filter(pk=submission_id).exists():
        return
    parts = submission_dir(project_id, submission_id).split('/')
    if not Project.objects.filter(pk=project_id).exists():
        parts = parts[:2]  # the project's folder
    media_remove.remove_folder(*parts)


def make_preview(job_pk):
    """Queue task: make and attach the preview of the DONE piece ``job_pk``; a deleted job is left out."""
    job = Job.objects.filter(pk=job_pk, status=JobStatus.DONE).select_related('sequence_submission').first()
    if job is None or not is_piece(job):
        return
    project_id = job.sequence_submission.project_id
    try:
        frame = _last_frame(job)
        content = generate_thumbnail(frame, formats=('PNG',), max_pixels=MAX_PIXELS)
        if content is not None:
            _store(job, project_id, content)
    finally:
        _remove_leftovers(project_id, job.sequence_submission_id)


def remove_with_job(job):
    """Remove the preview of the locked piece ``job`` once its delete commits; its frames stay (``SET_NULL``)."""
    name = job.thumbnail.name if is_piece(job) and job.thumbnail else ''
    if name:
        transaction.on_commit(lambda: _storage().delete(name), robust=True)

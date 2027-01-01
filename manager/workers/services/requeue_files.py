# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The output files of a job that goes back to the queue (issue #252).

A worker uploads its output before the final status report, so a job
requeued afterwards still points at that attempt's ``output_file`` and
``thumbnail``.  Left alone, a QUEUED job shows a stale picture, a
standalone job without a thumbnail gets a server-side one from the stale
file, and the next upload leaves the old files unreferenced on disk.

Every path that returns a job with an upload to the queue calls one of the two
helpers here, inside its own ``transaction.atomic()``:

* :func:`clear_job_files` for a locked ``Job`` instance that is then saved;
* :func:`clear_files_of` for a locked id list that a queryset ``update()``
  then writes (it must run before that update, which erases the names).

Both clear the two fields and delete the stored files only on commit
(``on_commit``, robust), so a rolled-back requeue keeps them.  An upload that
replaces an earlier one (``worker_job_writes``) deletes the old file the same way.

``retry_sound`` needs no clean-up: an audio job's ``output_file`` is written together
with DONE, so the ERROR or CANCELED ones it requeues hold no upload.
"""

import logging

from django.db import transaction

from ..models import Job

logger = logging.getLogger(__name__)

FILE_FIELDS = ('output_file', 'thumbnail')


def delete_on_commit(names_by_field):
    """Delete ``{field: [storage name]}`` once the surrounding transaction commits."""
    named = [(field, name) for field, names in names_by_field.items() for name in names if name]
    if not named:
        return

    def _delete():
        for field, name in named:
            try:
                Job._meta.get_field(field).storage.delete(name)
            except Exception:
                logger.exception("Could not remove the file %s, which no job names any more.", name)

    transaction.on_commit(_delete, robust=True)


def clear_job_files(job):
    """Clear ``job``'s output and thumbnail in memory and delete the files on commit.

    The caller's ``save(update_fields=...)`` must include :data:`FILE_FIELDS`.
    With ``output_file`` empty the save schedules no server-side thumbnail.

    Returns:
        :data:`FILE_FIELDS`, for the caller's ``update_fields``.
    """
    names = {field: [getattr(job, field).name] for field in FILE_FIELDS}
    for field in FILE_FIELDS:
        setattr(job, field, None)
    delete_on_commit(names)
    return FILE_FIELDS


def clear_files_of(job_ids):
    """Read the storage names of the locked jobs ``job_ids`` and delete those files on commit.

    Returns:
        The ``update()`` keywords that clear both fields.
    """
    names = {field: [] for field in FILE_FIELDS}
    for row in Job.objects.filter(pk__in=list(job_ids)).values_list(*FILE_FIELDS):
        for field, name in zip(FILE_FIELDS, row):
            names[field].append(name)
    delete_on_commit(names)
    return {field: None for field in FILE_FIELDS}

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The stored output of one job, as an admin reads it (#889).

``Job.last_output`` is what the last worker report brought: the end of Blender's output, or the summary of an
Unreal render.  It stays when the job goes back to the queue after a failure, so it may belong to an earlier try
than the one that runs now.  The text is masked here, when it is read, so rows stored long ago are covered too.
"""

from shared.log_masking import mask, readable
from shared.render_output import was_cut

from ..models import JobStatus
from ..models.job_failures import UNCOUNTED


def _origin(job):
    """``(machine, try)`` the stored output came from; either may be ``None`` when it is not known.

    Every failure report leaves a row, and one that ends well does not.  A job a machine only gave back was no try.
    """
    failures = sorted(job.failures.all(), key=lambda row: (row.failed_at, row.pk))
    tries = sum(row.kind not in UNCOUNTED for row in failures)
    if job.status != JobStatus.DONE and failures:
        return failures[-1].worker_name, None if failures[-1].kind in UNCOUNTED else tries
    machine = job.assigned_worker.name if job.assigned_worker else None
    return machine, tries + 1 if job.status == JobStatus.DONE else None


def stored_output(job):
    """The fields of ``JobLastOutputSerializer``."""
    machine, attempt = _origin(job) if job.last_output else (None, None)
    return {
        'renderer': job.renderer, 'machine': machine, 'attempt': attempt,
        'cut': was_cut(job.last_output), 'text': mask(readable(job.last_output)),
    }

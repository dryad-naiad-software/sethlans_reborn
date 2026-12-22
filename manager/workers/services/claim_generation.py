# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which claim a worker's job write speaks for (issue #224).

``Job.claim_generation`` goes up by one at every claim.  A job requeued and
claimed again, even by the same worker, therefore has a new number, and a
late write from the earlier attempt (RENDERING, same worker) no longer
matches.  The worker sends the number of the claim answer in
``CLAIM_GENERATION_HEADER``; :func:`bind_claim` notes it on the request's
``Worker`` object, and every worker write checks it with :func:`holds_claim`
on the locked job row.  A missing or unusable header matches no job, not even
one still at 0 (RENDERING when the counter was added).
"""

from shared.claim_header import CLAIM_GENERATION_HEADER

# A value no job has: what a missing or unusable header counts as.
_NEVER = -1


def _parse(raw):
    if raw is None:
        return _NEVER
    return int(raw) if raw.isascii() and raw.isdigit() and len(raw) <= 9 else _NEVER


def bind_claim(request):
    """Note on the calling worker (if it is one) the claim its request speaks for."""
    worker = getattr(request.user, 'worker_profile', None)
    if worker is not None:
        worker.sent_claim_generation = _parse(request.headers.get(CLAIM_GENERATION_HEADER))


def holds_claim(job, worker):
    """Whether ``job`` is assigned to ``worker`` under the claim its request speaks for."""
    return job.assigned_worker_id == worker.pk and job.claim_generation == getattr(worker, 'sent_claim_generation', _NEVER)

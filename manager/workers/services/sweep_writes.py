# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The heartbeat sweep's lock-free filter of its test rows (UP-5 "No lock for a
pair that only waits"; per-machine memory test FR-MT-P-3).

:func:`writing_rows` reads each test row's key job and the smart pilot plan
without any lock and keeps the rows whose pair the plan would give a pilot or
a record now.  A pair that only waits for its vendor's lead is dropped, so it
costs no ``lock_project`` and no ``lock_workers()`` on a heartbeat; it keeps
reading past such rows until ``limit`` rows would write.  The plan is read
again under the locks before anything is written.  The eligible pairs are
read once per build and the project once per project in a sweep, and the key
job is carried on the row (``row['job']``), so no row costs a repeated query.
"""

from django.db.models import Case, IntegerField, Q, Value, When

from ..constants import UnrealKind
from ..models import Job, JobStatus, Project
from ..renderers.unreal_machine import refuses_asset
from .machine_tests import eligible_pairs, would_write
from .unreal_target import Target

TEST = 'test'


def key_waits(asset_id, target_hash):
    """Whether a QUEUED render or audio job of the key still waits (cheap; re-run under the project lock)."""
    return Job.objects.filter(asset_id=asset_id, status=JobStatus.QUEUED).filter(
        Q(unreal_kind=UnrealKind.RENDER, unreal_target_sha256=target_hash)
        | Q(unreal_kind=UnrealKind.AUDIO, sequence_submission__piece_target_sha256=target_hash),
    ).exists()


def key_job(asset_id, target_hash):
    """The render job whose target builds the key's pilot, or ``None`` when nothing waits."""
    if not key_waits(asset_id, target_hash):
        return None
    return Job.objects.filter(
        asset_id=asset_id, unreal_kind=UnrealKind.RENDER, unreal_target_sha256=target_hash,
    ).select_related('asset').order_by(
        Case(When(status=JobStatus.QUEUED, then=Value(0)), default=Value(1), output_field=IntegerField()),
        'submitted_at', 'pk',
    ).first()


def writing_rows(worker_pk, rows, limit):
    """``rows`` with the test rows that would write (at most ``limit``, each carrying its ``job``); no lock."""
    kept, writing, projects, pairs = [], 0, {}, {}
    for row in rows:
        if row['role'] != TEST:
            kept.append(row)
            continue
        if writing >= limit:
            continue
        job = key_job(row['asset'], row['target'])
        if job is None:
            continue
        if row['project'] not in projects:
            projects[row['project']] = Project.objects.filter(pk=row['project']).first()
        project = projects[row['project']]
        if job.engine_build not in pairs:
            pairs[job.engine_build] = eligible_pairs(job.engine_build, asset_id=None)
        offered = [pair for pair in pairs[job.engine_build] if not refuses_asset(pair[0], job.asset_id)]
        if project is not None and would_write(project, job.asset, Target.of(job), worker_pk, offered):
            kept.append({**row, 'job': job})
            writing += 1
    return kept

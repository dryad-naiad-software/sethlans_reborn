# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What a failed or refused Unreal job does to the memory results of its machine.

Both writers only set ``stale_reason`` (``job_failed``): the pair is then
``retest_due`` and tests itself, never from another machine's result.  Run
them after ``lock_workers()`` (Job rows, Worker rows, then the records by pk).
"""

import logging

from django.db.models import Exists, OuterRef

from ..constants import UnrealKind
from ..models import FailureKind, JobFailure, UnrealMeasurement
from ..models.unreal_measurement import SOURCE_REFERENCE as REFERENCE
from ..models.unreal_measurement import STALE_JOB_FAILED as JOB_FAILED
from ..renderers.unreal_machine import FITS
from .row_locks import lock_own_rows

logger = logging.getLogger(__name__)


def key_target(job):
    """The measurement target of an Unreal job's key: an audio job's is its submission's piece key."""
    if job.unreal_kind == UnrealKind.AUDIO:
        return job.sequence_submission.piece_target_sha256 if job.sequence_submission_id else ''
    return job.unreal_target_sha256


def refused_test():
    """The ``Exists`` of a measurement record whose memory test its machine refused: repeating it changes nothing."""
    return Exists(JobFailure.objects.filter(job=OuterRef('pilot_job_id'), kind=FailureKind.REFUSED))


def reported_record_pk(job):
    """The pk of the record the job's accepted memory report named, else ``None``.

    Read it before the report is cleared.  The report is the worker's: anything but a whole number is ``None``.
    """
    stored = job.unreal_memory_report
    report = stored.get('report') if isinstance(stored, dict) else None
    pk = report.get('measurement_id') if isinstance(report, dict) else None
    return pk if isinstance(pk, int) and not isinstance(pk, bool) else None


def _stale(records):
    """Lock ``records`` by pk and stale those that are not yet; returns the locked pks."""
    pks = list(lock_own_rows(records).order_by('pk').values_list('pk', flat=True))
    if pks:
        UnrealMeasurement.objects.filter(pk__in=pks, current=True, stale_reason='').update(stale_reason=JOB_FAILED)
    return pks


def stale_reference_records(job, worker):
    """RT-3: a machine failure of an Unreal job on a reference-derived record stales that record (``job_failed``).

    The record is the one the job's memory report named, else every current reference-derived record of
    the job's key on ``worker``.  The pair then pilots for itself (UP-5 step 2 is skipped).  Returns the
    staled pks.
    """
    reported = reported_record_pk(job)
    records = UnrealMeasurement.objects.filter(worker=worker, current=True, verdict_source=REFERENCE)
    if reported is not None:
        records = records.filter(pk=reported)
    else:
        records = records.filter(asset_id=job.asset_id, overrides_sha256=job.asset.project.unreal_overrides_sha256,
                                 target_sha256=key_target(job))
    pks = _stale(records)
    if pks:
        logger.info("Job %s failed on worker %s; its reference-derived results %s are re-tested.", job.pk, worker.name, pks)
    return pks


def stale_fits_records(job, worker):
    """A refused render: every ``fits`` result of the job's asset on ``worker`` is tested again.

    All of the asset's, not only the job's key: a result that covers the key would give it back at once.  A
    record that is failed, running or already stale is left alone.  Returns the staled pks.
    """
    pks = _stale(UnrealMeasurement.objects.filter(
        worker=worker, asset_id=job.asset_id, current=True, verdict=FITS, stale_reason=''))
    if pks:
        logger.info("Worker %s refused job %s; its results %s of asset %s are re-tested.", worker.name, job.pk, pks,
                    job.asset_id)
    return pks

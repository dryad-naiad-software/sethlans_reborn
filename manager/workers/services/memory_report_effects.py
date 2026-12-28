# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The effects of an accepted memory report (Unreal per-machine memory test
FR-MT-S-3), called by ``memory_report`` with the Job, the
caller's Worker row and the records locked.

* :func:`feed_back` -- the report's ``job_peak_mb`` raises the
  record's ``job_peak_max_mb`` when larger; the record becomes
  ``does_not_fit`` on a ``self`` spill (``verdict_source='spill'``) or when
  ``result peak + baseline_used_mb > floor(total x 0.93)``
  (``'job_peak'``), with ``lower_bound_mb = max(result peak, job_peak_mb)``.
  The same UPDATE asks for the second test with texture streaming on where
  the rule holds (``streaming_retry.reason_after_report``, #787), so nobody
  sees a final ``does_not_fit`` in between.  A later ``self`` spill still asks
  when the report that turned the result could not.
  The update is ``WHERE pk AND current AND verdict='fits'``; for a derived
  record its current ``fits`` covering record becomes ``does_not_fit`` too.
* :func:`adopt_driver` and :func:`mark_no_spill_check` -- UP-9: a reference-derived record adopts the first
  driver reported for it; ``spilled`` null after a render launch makes it ``retest_due``.
* :func:`add_warning` -- a piece's or audio job's spill adds one
  warning to its version (the submission row is locked here, after the
  records).  :func:`note_streaming` adds the note that a finished piece was
  rendered with texture streaming on (#732), the same way.
* :func:`pair_state` -- the pair state of the record's pair.
"""

import logging

from django.db.models import Q

from shared.unreal.shots_result import clean_text
from shared.unreal.vram_gate import fits_result

from ..constants import UnrealKind
from ..constants_sequence import MAX_SUBMISSION_WARNINGS
from ..constants_unreal import system_labels
from ..models import Job, JobStatus, SequenceSubmission, UnrealMeasurement
from ..parent_status import lock_parent
from ..renderers.unreal_machine import DOES_NOT_FIT, FITS, NOT_TRIED, current_records, pair_state_case
from ..serializers.memory_report import SPILL_CONTENTION, SPILL_SELF
from ..models.unreal_measurement import SOURCE_REFERENCE as REFERENCE
from ..models.unreal_measurement import STALE_NO_SPILL_CHECK as NO_SPILL_CHECK
from .failure_records import reported_record_pk
from .streaming_retry import ran_with_streaming, reason_after_report

logger = logging.getLogger(__name__)

# No machine or card names (UR-OW-7): the warning reaches every owner of the version.
SPILL_WARNING = ("A machine ran out of graphics card memory on {job}; "
                 "the rest of this version goes to cards where it fits.")
CONTENTION_WARNING = ("A machine's graphics card memory was squeezed by another program during "
                      "{job}.")
# The same for every machine and shot, so a version has it once (#732).
STREAMING_NOTE = ("Some shots were rendered with texture streaming on because they did not fit a graphics card "
                  "otherwise. The first frame after a cut can look slightly soft.")
TWO_SYSTEMS_NOTE = ("The shots of this version were rendered on two systems ({systems}); their pictures can differ "
                    "slightly.")
_STILL_FITS = Q(current=True, verdict=FITS)
# An earlier report turned the result and could not ask for the second test with texture streaming on (#787).
_TURNED_UNASKED = Q(current=True, verdict=DOES_NOT_FIT, verdict_source__in=('spill', 'job_peak'), stale_reason='',
                    streaming_forced=False)


def _result_peak(record):
    """``max(peak_mb, job_peak_max_mb or 0)``."""
    return max(record.peak_mb or 0, record.job_peak_max_mb or 0)


def _over_line(peak, record):
    """The result peak plus the pilot's baseline is over the card's 93% line (unknown figures: no)."""
    total, baseline = record.gpu_total_mb, record.baseline_used_mb
    if not total or baseline is None:
        return False
    return not fits_result(peak, total, baseline)


def _mark_covering(covering, source, bound, data):
    """A derived record's covering record ``covering`` becomes ``does_not_fit`` while current and fits."""
    lower = max(_result_peak(covering), bound)
    changed = UnrealMeasurement.objects.filter(_STILL_FITS, pk=covering.pk).update(
        verdict=DOES_NOT_FIT, verdict_source=source, lower_bound_mb=lower,
        stale_reason=reason_after_report(covering, data))
    return changed > 0


def _ask_after_all(record, data):
    """A ``self`` spill of a result an earlier report turned without asking: the second test is asked for now.

    So the order of two reports of one result does not decide it.  A job that was ended in between stays ended.
    """
    reason = reason_after_report(record, data)
    if data['spill_cause'] == SPILL_SELF and reason:
        UnrealMeasurement.objects.filter(_TURNED_UNASKED, pk=record.pk).update(stale_reason=reason)


def _updates(record, data):
    """``(updates, source)``: the raised job peak and, past the 93% line or on a ``self`` spill, the verdict."""
    job_peak = data['job_peak_mb']
    raised = record.job_peak_max_mb
    if job_peak is not None and job_peak > (raised or 0):
        raised = job_peak
    peak = max(record.peak_mb or 0, raised or 0)
    source = None
    if data['spill_cause'] == SPILL_SELF:
        source = 'spill'
    elif _over_line(peak, record):
        source = 'job_peak'
    updates = {} if raised == record.job_peak_max_mb else {'job_peak_max_mb': raised}
    if source is not None:
        updates.update(verdict=DOES_NOT_FIT, verdict_source=source, lower_bound_mb=max(peak, job_peak or 0),
                       stale_reason=reason_after_report(record, data))
    return updates, source


def feed_back(record, covering, data):
    """Step (3) of FR-MT-S-3 on the locked current ``record``.

    ``covering`` is its locked covering record of the same pair, or ``None``.
    Returns ``(record verdict changed, covering verdict changed)``.
    """
    updates, source = _updates(record, data)
    if not updates or not UnrealMeasurement.objects.filter(_STILL_FITS, pk=record.pk).update(**updates):
        for row in filter(None, (record, covering)):
            _ask_after_all(row, data)
        return False, False
    if source is None:
        return False, False
    logger.info("Worker %s, card kind %s: result %s does not fit any more (%s, at least %s MB).",
                record.worker_hostname, record.card_kind, record.pk, source, updates['lower_bound_mb'])
    if covering is None:
        return True, False
    marked = _mark_covering(covering, source, updates['lower_bound_mb'], data)
    if not marked:
        _ask_after_all(covering, data)
    return True, marked


def adopt_driver(record, driver):
    """UP-9: a reference-derived ``record`` with no driver stores the reported one, staling nothing.

    Returns whether it was stored; the caller then treats ``record`` as having ``driver`` (the driver re-test is applied
    to the pair's other current records as usual).
    """
    if not driver or record.driver_version or record.verdict_source != REFERENCE:
        return False
    UnrealMeasurement.objects.filter(pk=record.pk).update(driver_version=driver)
    record.driver_version = driver
    return True


def mark_no_spill_check(record, data):
    """UP-9: ``spilled`` null after a render launch on a reference-derived ``record`` still ``fits`` stales it.

    The pair is then ``retest_due`` and the sweep gives it a pilot of its own (never another derived
    record).  A report with no render launch (the warm-up's) never stales.
    """
    if record.verdict_source != REFERENCE or data['spilled'] is not None or not data['render_launched']:
        return False
    changed = UnrealMeasurement.objects.filter(_STILL_FITS, pk=record.pk, stale_reason='').update(
        stale_reason=NO_SPILL_CHECK)
    if changed:
        logger.info("Worker %s, card kind %s: result %s has no spill check; it is re-tested.",
                    record.worker_hostname, record.card_kind, record.pk)
    return changed > 0


def _warning_text(job, data):
    template = {SPILL_SELF: SPILL_WARNING, SPILL_CONTENTION: CONTENTION_WARNING}.get(data['spill_cause'])
    if data['spilled'] is not True or template is None:
        return None
    return clean_text(template.format(job=job.name))


def add_warning(job, data):
    """Step (4): a piece's or audio job's spill adds its warning to the version once."""
    text = _warning_text(job, data)
    if text is not None and job.sequence_submission_id is not None:
        add_to_version(job.sequence_submission_id, text)


def note_streaming(job, worker):
    """A picture piece ``worker`` finished: the version says once that texture streaming was on (#732).

    ``job`` is the locked piece.  Only when the result its accepted memory report named is a second test that
    really streamed, of this worker and the piece's own key.  The record is read, not locked: neither of the two
    fields changes once a render used it.
    """
    pk = reported_record_pk(job)
    if pk is None or job.sequence_submission_id is None:
        return
    record = UnrealMeasurement.objects.filter(
        pk=pk, worker_id=worker.pk, asset_id=job.asset_id, target_sha256=job.unreal_target_sha256).first()
    if record is not None and ran_with_streaming(record):
        add_to_version(job.sequence_submission_id, STREAMING_NOTE)


def note_two_systems(job):
    """A picture piece is DONE: the version says once that its shots come from two operating systems (#751).

    ``job`` is the locked piece.  The version's row is locked by the caller's refresh, so of two pieces that finish
    together the second reads the first.
    """
    systems = {job.unreal_system, *Job.objects.filter(
        sequence_submission=job.sequence_submission_id, unreal_kind=UnrealKind.RENDER, status=JobStatus.DONE,
    ).exclude(unreal_system__in=('', job.unreal_system)).order_by().values_list('unreal_system', flat=True).distinct()}
    if len(systems - {''}) > 1:
        add_to_version(job.sequence_submission_id, TWO_SYSTEMS_NOTE.format(systems=system_labels(systems)))


def add_to_version(submission_pk, text):
    """Add ``text`` to the version's warnings unless it is there; takes the submission lock."""
    submission = lock_parent(SequenceSubmission, submission_pk)
    if submission is None:
        return
    warnings = list(submission.warnings or [])
    if text in warnings:
        return
    # At the cap the older warnings give way (``sound_runs.merged_warnings``), so this one is kept.
    SequenceSubmission.objects.filter(pk=submission.pk).update(
        warnings=(warnings + [text])[-MAX_SUBMISSION_WARNINGS:])


def pair_state(record, worker):
    """The pair state of ``record``'s pair (its key, the caller, its kind) now; ``not_tried`` without one."""
    state = current_records(record.asset_id, record.overrides_sha256, record.target_sha256).filter(
        worker_id=worker.pk, card_kind=record.card_kind,
    ).annotate(_pair_state=pair_state_case()).order_by('-pk').values_list('_pair_state', flat=True).first()
    return state or NOT_TRIED

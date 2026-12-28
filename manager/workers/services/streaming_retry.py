# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The second memory test with texture streaming on (#732).

When a card's memory test, or a render after it, does not fit, the same (worker, card kind) pair is
tested once more with texture streaming on, which needs less card memory.
What fits without it stays as it is.

* :func:`reason_after_result` -- storing a pilot result sets the record's
  ``stale_reason`` to ``try_streaming`` when the rule holds; the pair is then
  ``retest_due`` and the usual re-test path makes the pilot.  Only the result
  of a test without streaming can set it, so there is one second test at most.
* :func:`reason_after_report` -- the same for a render that needs more than
  its memory test found (#787): its accepted memory report turns the result
  into ``does_not_fit``, and the reason goes into that same write.
* :func:`next_test_streams` -- the one question the plan, the coverage and
  ``machine_pilots.create_pilot`` ask.  Any other reason for a re-test (a
  driver change above all) starts again without streaming.
* :func:`ran_with_streaming` and :func:`decisive_reserve_mb` -- what a text
  may say about a record.
* :func:`warn_failed_second_tests` -- a second test that ends without a
  verdict stores nothing: its pair reads ``does_not_fit`` from the first
  result (``renderers.unreal_machine.second_test_ended_q``).  The callers
  that end one only log it.
"""

import logging

from ..models import UnrealMeasurement
from ..models.unreal_measurement import STALE_TRY_STREAMING
from ..renderers.unreal_machine import DOES_NOT_FIT, second_test_ended_q

logger = logging.getLogger(__name__)

# ``shared.unreal.render_context.TEXTURE_STREAMING_VALUES``: what a render with streaming on reports.
FULLY_LOAD = 'fully_load'


def _value(record, name):
    """A field of a record (an object or a values row)."""
    return record[name] if isinstance(record, dict) else getattr(record, name)


def next_test_streams(record):
    """Whether the pair's next test renders with texture streaming on; ``record`` is its current one or ``None``."""
    return record is not None and _value(record, 'stale_reason') == STALE_TRY_STREAMING


def reason_after_result(record, data):
    """The ``stale_reason`` of the locked ``record`` (before the write) once the result ``data`` is stored.

    ``try_streaming`` for a current result of a test without streaming that does not fit, when the worker says
    streaming can be switched on and the peak came from the render, not from loading.  A reason already there
    (the driver changed) is kept.
    """
    if not record.current or record.stale_reason or record.streaming_forced:
        return record.stale_reason
    rendered = data['peak_source'] == 'csv' or data['peak_phase'] == 'render'
    if data['verdict'] == DOES_NOT_FIT and data['streaming_possible'] and rendered:
        return STALE_TRY_STREAMING
    return ''


def reason_after_report(record, data):
    """The ``stale_reason`` of the locked, current ``record`` that the memory report ``data`` turns into ``does_not_fit``.

    ``streaming_possible`` is yes only for a figure of the render, as the worker knows it; it is missing when the
    worker does not know.  What another program did in the same render does not matter: alone it never turns a result.
    """
    if record.stale_reason or record.streaming_forced:
        return record.stale_reason
    if data.get('streaming_possible') is True:
        return STALE_TRY_STREAMING
    return ''


def ran_with_streaming(record):
    """Whether the result comes from a second test that really rendered with texture streaming on."""
    return bool(_value(record, 'streaming_forced')) and _value(record, 'texture_streaming') == FULLY_LOAD


def decisive_reserve_mb(record):
    """The reserve in the peak when only the reserve made the second test not fit, else 0.

    The worker adds it only to a peak that would fit, so a ``does_not_fit`` straight from the test with a reserve
    has no other cause.  A later spill or job peak (another ``verdict_source``) is a real shortage.
    """
    if (not ran_with_streaming(record) or _value(record, 'verdict') != DOES_NOT_FIT
            or _value(record, 'verdict_source') != 'pilot'):
        return 0
    return _value(record, 'streaming_reserve_mb')


def warn_failed_second_tests(**filters):
    """Log a WARNING per current second test among ``filters`` that ended without a verdict (no lock, no write)."""
    ended = UnrealMeasurement.objects.filter(second_test_ended_q(), current=True, **filters).order_by('pk')
    for record in ended:
        logger.warning(
            "Unreal project %s: the memory test with texture streaming on ended without a result on worker %s, card "
            "kind %s (record %s); the first test counts, it does not fit (at least %s MB on a %s MB card).",
            record.project_id, record.worker_hostname, record.card_kind, record.pk, record.lower_bound_mb,
            record.gpu_total_mb)

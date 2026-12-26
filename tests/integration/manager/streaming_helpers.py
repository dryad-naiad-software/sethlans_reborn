# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Shared helpers for the tests of the second memory test with texture
streaming on (#732).  Not a test module.

:func:`first_result` takes a machine through its first test, which does not
fit and leaves the pair due a second one; :func:`second_pilot` through the
sweep that makes that one.  Both go through the real endpoints and run the
on-commit callbacks, so the fits-nowhere check of every step runs too.
"""

from workers.models import UnrealMeasurement
from workers.services import streaming_retry

from .fits_nowhere_helpers import PRESET_SIZE
from .machine_test_helpers import heartbeat
from .machine_verdict_helpers import dnf_body
from .unreal_pilot_helpers import claim, pilots, post_result, record_of

FORCE_KEY = 'unreal.force_texture_streaming'
FIRST_PEAK = 8102   # ``dnf_body()``: the lower bound the first test leaves
SECOND_PEAK = 7600  # the second test's own figure
START = "This render does not fit on any graphics card that is on. On the largest card tried"
OPTIONS = ("Options: render at a lower resolution, use draft settings, or add a machine with a larger card "
           "and render again.")


def streaming_text(total, lower, size=PRESET_SIZE):
    """The stop's text when the largest card was tried with texture streaming on, word for word."""
    return (f"{START} it does not fit, also with texture streaming on: at least {lower} MB on a {total} MB card "
            f"{size}. {OPTIONS}")


def reserve_text(total, lower, size=PRESET_SIZE):
    """The stop's text when only the reserve made it not fit, word for word."""
    return (f"{START} ({total} MB), with texture streaming on, it needs about {lower} MB, including a 512 MB "
            f"reserve, {size}. {OPTIONS}")


def second_body(verdict='fits', **overrides):
    """A second test's ``pilot-result/`` body: it streamed and peaked at ``SECOND_PEAK``."""
    body = dnf_body(peak_mb=SECOND_PEAK, card_delta_peak_mb=SECOND_PEAK, csv_local_used_peak_mb=None,
                    peak_source='card', texture_streaming='fully_load', game_overrides='preset', verdict=verdict,
                    lower_bound_mb=SECOND_PEAK if verdict == 'does_not_fit' else None)
    body.update(overrides)
    return body


def post(client, worker, pilot, body, capture):
    """Claim ``pilot`` as ``worker`` and post its result, on-commit callbacks included; the stored record."""
    assert claim(client, pilot, worker).status_code == 200
    with capture(execute=True):
        resp = post_result(client, pilot.pk, body)
    assert resp.status_code == 200, resp.data
    return record_of(pilot)


def newest_pilot(asset, worker):
    return [pilot for pilot in pilots(asset) if pilot.target_worker_id == worker.pk][-1]


def first_result(client, worker, asset, capture, **overrides):
    """``worker``'s first test of the one waiting key, which does not fit; its record."""
    heartbeat(client, worker, capture)
    body = dnf_body(**{'streaming_possible': True, **overrides})
    return post(client, worker, newest_pilot(asset, worker), body, capture)


def second_pilot(client, worker, asset, capture, **overrides):
    """The pilot of ``worker``'s second test, still QUEUED."""
    first = first_result(client, worker, asset, capture, **overrides)
    heartbeat(client, worker, capture)
    pilot = newest_pilot(asset, worker)
    assert pilot.pk != first.pilot_job_id and record_of(pilot).streaming_forced
    return pilot


def forced(record, **fields):
    """Make ``record`` a second test's, with ``fields``."""
    UnrealMeasurement.objects.filter(pk=record.pk).update(streaming_forced=True, **fields)
    record.refresh_from_db()
    return record


def spy_warning(mocker):
    return mocker.patch.object(streaming_retry.logger, 'warning')

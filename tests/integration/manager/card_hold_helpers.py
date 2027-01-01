# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared helpers for the tests of a version that stops graphics cards (#785).  Not a test module."""

from django.utils import timezone

from workers.models import Asset

from .job_retry_helpers import patch_error
from .unreal_pilot_helpers import claim, fits_record, ready_worker

# Written out, not imported: people read it on the project's page.
NOTE = ("Stopped: this version made the graphics cards of 2 machines stop answering. Change the project and send it "
        "again, or ask an admin to let it go on.")
HUNG = 'Unreal render ended early. The graphics card stopped answering.'


def ready_machine(make_worker_client, hostname):
    """A machine ready for Unreal; ``(worker, client)``."""
    worker, client, _token = make_worker_client(hostname)
    return ready_worker(worker), client


def card_stops(machine, job, capture):
    """``machine`` claims ``job`` and its graphics card stops answering; what runs on commit has run."""
    worker, client = machine
    if job.unreal_kind == 'render':
        fits_record(job.asset, job.unreal_target_sha256, worker)
    resp = claim(client, job, worker)
    assert resp.status_code == 200, resp.data
    with capture(execute=True):
        resp = patch_error(client, job, HUNG, failure_kind='card_fault')
    assert resp.status_code == 200, resp.data


def hold(asset):
    """Put the version on hold, as two machines would."""
    Asset.objects.filter(pk=asset.pk).update(card_hold_since=timezone.now())


def is_held(asset):
    return Asset.objects.get(pk=asset.pk).card_hold_since is not None


def release(client, asset):
    return client.post(f'/api/assets/{asset.pk}/release-hold/')

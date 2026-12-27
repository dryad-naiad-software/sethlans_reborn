# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Shared helpers for the tests of a worker that refuses a job (#751, UL-PIC-4).  Not a test module.

The fixtures ``unreal`` and ``refusal_other`` are in ``conftest.py``.
"""

from ..job_retry_helpers import JOBS, patch_error

REASON = 'This card cannot trace rays on this system.'
REFUSED = f"A computer of the farm refused this job: {REASON}"
NOBODY = f"No computer of the farm can do this: {REASON}"


def refuse(client, job):
    resp = patch_error(client, job, REASON, failure_kind='refused')
    assert resp.status_code == 200, resp.data
    return resp


def job_of(admin_client, job):
    resp = admin_client.get(f'{JOBS}{job.pk}/')
    assert resp.status_code == 200, resp.data
    return resp.data

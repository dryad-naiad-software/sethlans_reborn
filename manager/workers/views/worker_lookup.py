# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker's uuid in the URL (worker management WM-NM-1).

Every per-worker route on ``/api/heartbeat/`` takes ``Worker.uuid``; the
router only matches the canonical lowercase hyphenated form, so any other
segment is a plain 404.  The action resolves the uuid to the row's pk once
and passes the pk to the services, which keep working by pk (foreign keys,
row locks).
"""

from rest_framework import status
from rest_framework.response import Response

from ..models import Worker

WORKER_UUID_REGEX = r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
NOT_FOUND_DETAIL = "Worker not found."


def worker_pk_for(worker_uuid):
    """Return the pk of the worker with this uuid, or ``None`` when there is none."""
    return Worker.objects.filter(uuid=worker_uuid).values_list('pk', flat=True).first()


def worker_not_found():
    """Return the 404 answer for an unknown worker uuid."""
    return Response({"detail": NOT_FOUND_DETAIL}, status=status.HTTP_404_NOT_FOUND)

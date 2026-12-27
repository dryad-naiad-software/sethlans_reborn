# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a heartbeat notes when the worker was last ready for Unreal (#751, UL-MGR-3).

``Worker.unreal_ready_at`` tells a machine that is just back from a restart from one that lost its share for good.
"""

from datetime import timedelta

import pytest
from django.utils import timezone

from workers.models import Worker

from .gpu_memory_reader_helpers import HB, payload_of, reading
from .unreal_helpers import caps

pytestmark = pytest.mark.django_db
READING, NO_CARD = payload_of(reading()), payload_of(reading(card=False))


@pytest.mark.parametrize('registration', [{}, {'os': 'Windows'}], ids=['heartbeat', 'registration'])
@pytest.mark.parametrize('body, ready', [
    ({'unreal_capabilities': caps(), 'gpu_memory': READING}, True),
    ({'unreal_capabilities': caps(reachable=False), 'gpu_memory': READING}, False),
    ({'unreal_capabilities': caps(), 'gpu_memory': NO_CARD}, False),
    ({'unreal_capabilities': caps()}, False),
    ({}, False),
], ids=['ready', 'share-lost', 'no-card', 'no-reading', 'nothing-said'])
def test_set_only_when_ready_and_never_cleared(admin_client, make_worker_client, registration, body, ready):
    """#751, UL-MGR-3: from both kinds of heartbeat; no answer shows it."""
    worker, client, _token = make_worker_client('ready-at')
    earlier = timezone.now() - timedelta(minutes=5)
    Worker.objects.filter(pk=worker.pk).update(unreal_ready_at=earlier)
    resp = client.post(HB, {'hostname': 'ready-at', **registration, **body}, format='json')
    assert resp.status_code == 200, resp.data
    worker.refresh_from_db()
    assert (worker.unreal_ready_at > earlier) is ready and worker.unreal_ready_at <= worker.last_seen
    assert 'unreal_ready_at' not in resp.data and 'unreal_ready_at' not in admin_client.get(HB).data[0]

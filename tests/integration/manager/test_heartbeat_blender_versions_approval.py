# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The required Blender versions go only to an accepted worker (#496)."""

import pytest
from django.utils import timezone

from workers.constants_worker import WorkerApproval

HEARTBEAT_URL = '/api/heartbeat/'
REGISTRATION = {'hostname': 'inthost', 'os': 'Linux', 'ip_address': '10.0.0.5'}
PERIODIC = {'hostname': 'inthost'}


@pytest.mark.django_db
@pytest.mark.parametrize('body', [REGISTRATION, PERIODIC], ids=['registration', 'periodic'])
@pytest.mark.parametrize('approval, disabled, expected', [
    (WorkerApproval.PENDING, False, False), (WorkerApproval.ACCEPTED, False, True),
    (WorkerApproval.ACCEPTED, True, True),
], ids=['pending', 'accepted', 'accepted-disabled'])
def test_required_versions_only_for_accepted(worker_with_token, default_version, approval, disabled, expected, body):
    """#496: a pending worker's answer has no required_blender_versions key; an accepted one's (disabled or not) has it."""
    worker, client = worker_with_token
    worker.approval = approval
    worker.disabled_at = timezone.now() if disabled else None
    worker.save(update_fields=['approval', 'disabled_at'])
    resp = client.post(HEARTBEAT_URL, data=body, format='json')
    assert resp.status_code == 200
    assert ('required_blender_versions' in resp.data) is expected
    if expected:
        assert any(v['series'] == '4.2' for v in resp.data['required_blender_versions'])

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The answers about logs (#895) as ``log.types.ts`` declares them, against the real ones."""
import pytest
from django.utils import timezone

from shared.log_lines import LEVELS
from workers.models import Worker
from workers.services.worker_logs import STATES

from ._ts_shape_checker import TsShapes
from .test_project_renderer_contract import SERVICES

SHAPES = TsShapes.from_file(SERVICES / 'log.types.ts')


@pytest.mark.django_db
def test_the_answers_have_the_declared_shapes(admin_client):
    worker = Worker.objects.create(hostname='box', approval='accepted', can_send_log=True, last_seen=timezone.now())
    address = f'/api/heartbeat/{worker.uuid}/log/'
    answers = [
        (admin_client.get(address), 200, 'MachineLog'),
        (admin_client.post(address), 202, 'MachineLogRequest'),
        (admin_client.get(address), 200, 'MachineLog'),
        (admin_client.get('/api/manager-log/'), 200, 'ManagerLog'),
    ]
    for answer, status, shape in answers:
        assert answer.status_code == status
        assert SHAPES.object_errors(answer.json(), shape) == []
        assert set(answer.json()) == set(SHAPES.fields(shape))


def test_the_page_knows_every_state_and_level():
    assert SHAPES.literals('MachineLogState') == set(STATES)
    assert SHAPES.literals('LogLevel') == set(LEVELS)

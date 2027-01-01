# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The manager's own log says which admin looked at which machine's log (#895)."""

from datetime import timedelta

import pytest
from django.utils import timezone

from workers.models import Worker, WorkerLog
from workers.services import worker_logs

pytestmark = pytest.mark.django_db


@pytest.fixture
def notes(monkeypatch, mocker):
    monkeypatch.setattr(worker_logs, '_noted', {})
    logger = mocker.patch.object(worker_logs, 'logger')
    return lambda: [(call.args[1], call.args[2]) for call in logger.info.call_args_list]


def test_each_look_is_noted_once_and_not_at_every_round(make_worker_client, notes, monkeypatch):
    """#895: asked, joined and read, for each user; an open page repeats all of it every few seconds."""
    worker, _client, _token = make_worker_client('noted')
    Worker.objects.filter(pk=worker.pk).update(can_send_log=True)
    worker.refresh_from_db()
    worker_logs.read(worker, 7)
    assert notes() == []  # there was nothing to read

    for _round in range(3):
        worker_logs.ask(worker.pk, 7)
        worker_logs.ask(worker.pk, 7)
        worker_logs.ask(worker.pk, 8)
        worker_logs.store(worker.pk, WorkerLog.objects.get().request_id, [], False)
        worker_logs.read(worker, 8)
        WorkerLog.objects.update(requested_at=timezone.now() - timedelta(minutes=1))
    first = [(7, 'asked for'), (8, 'joined the open request for'), (8, 'read')]
    assert notes() == first

    monkeypatch.setattr(worker_logs, 'NOTED_AGAIN_AFTER', timedelta(0))
    worker_logs.read(worker, 8)
    assert notes() == [*first, (8, 'read')]

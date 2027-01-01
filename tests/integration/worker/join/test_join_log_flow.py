# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#895: an admin reads a machine's log, on the join farm (``_harness``): the real manager routes and the real worker
modules against each other, from the admin's request over the heartbeat's answer to the worker's own sending.
"""
import logging
import threading
from collections import deque

import pytest

from shared.log_lines import MAX_LINES
from sethlans_worker_agent import config, log_request
from workers.models import WorkerLog

START = '[2026-01-31 12:00:00] [INFO] [worker] '


@pytest.fixture
def node(farm, monkeypatch):
    """An accepted machine with more lines in its log than are sent; nobody asked for it yet."""
    monkeypatch.setattr(log_request, '_answered', deque(maxlen=32))
    monkeypatch.setattr(log_request, '_busy', {})
    monkeypatch.setattr(log_request, '_noted', {})
    node = farm.enrolled_node('first', 'render-a')
    monkeypatch.setattr(config, 'WORKER_LOG_DIR', node.folder)
    lines = [f'{START}line {number}' for number in range(MAX_LINES)] + [
        f'{START}password=hunter2 in C:\\Users\\somebody\\scene.blend',
        '[2026-01-31 12:00:01] [ERROR] [worker] Render failed', 'Traceback (most recent call last):', 'MemoryError']
    (node.folder / 'worker.log').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return node


def _finish_sending():
    """Wait for the worker's sending thread, when one runs."""
    for thread in threading.enumerate():
        if thread.name == 'log-request':
            thread.join(timeout=20)
            assert not thread.is_alive()


def _shown(farm, node):
    response = farm.admin.get(f'/api/heartbeat/{node.uuid}/log/')
    assert response.status_code == 200, response.content
    return response.json()


def _messages(caplog):
    """What the worker wrote into its log about the readings."""
    return [record.getMessage() for record in caplog.records if record.name == log_request.__name__]


def test_an_admin_asks_and_the_next_heartbeat_brings_the_log_once(farm, node, admin_user, caplog):
    """#895: waiting until the heartbeat, then here: the newest lines, masked; a further heartbeat sends nothing."""
    caplog.set_level(logging.INFO)
    assert _shown(farm, node)['state'] == 'none'
    assert farm.admin.act(node, 'log').status_code == 202
    assert _shown(farm, node)['state'] == 'waiting'

    assert node.beat()
    _finish_sending()
    shown = _shown(farm, node)
    assert (shown['state'], shown['cut'], len(shown['lines'])) == ('here', True, MAX_LINES)
    assert shown['lines'][0]['text'] == '[worker] line 2'
    assert [(line['level'], line['text']) for line in shown['lines'][-2:]] == [
        ('INFO', '[worker] password=[redacted] in C:\\Users\\[redacted]\\scene.blend'),
        ('ERROR', '[worker] Render failed\nTraceback (most recent call last):\nMemoryError')]
    assert all(line['at'].endswith('Z') for line in shown['lines'])

    assert node.beat()
    _finish_sending()
    assert _shown(farm, node) == shown
    assert _messages(caplog) == [
        f"This machine's log was read for user {admin_user.pk}, to be sent to the manager."]


def test_an_id_that_was_answered_already_changes_nothing(farm, node, caplog):
    """#895: a worker that sends for an old id is refused, says so, and the admin keeps the copy."""
    assert farm.admin.act(node, 'log').status_code == 202
    request = {'id': str(WorkerLog.objects.get().request_id), 'user_id': 7}
    assert node.beat()
    _finish_sending()
    shown = _shown(farm, node)
    caplog.clear()

    log_request._answered.clear()  # a worker that was restarted remembers no id
    (node.folder / 'worker.log').write_text(f'{START}newer\n', encoding='utf-8')
    log_request.handle_answer({'log_request': request})
    _finish_sending()
    assert shown['state'] == 'here' and _shown(farm, node) == shown
    message = _messages(caplog)[-1]
    assert 'did not confirm' in message and 'HTTP 409' in message

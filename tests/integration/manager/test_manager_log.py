# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``GET /api/manager-log/``: the newest lines of the manager's own log (#895)."""

import pytest

from workers.views import log_actions

pytestmark = pytest.mark.django_db

URL = '/api/manager-log/'


def test_an_admin_reads_the_newest_lines_masked(admin_client, tmp_path, monkeypatch):
    """#895: shape, masking and no copy on the way."""
    log = tmp_path / 'manager.log'
    log.write_text('[2026-06-01 12:00:00] [WARNING] [workers.x] no login with password=abc\n', encoding='utf-8')
    monkeypatch.setattr(log_actions, 'manager_log_path', lambda: log)

    answer = admin_client.get(URL)

    assert answer.status_code == 200 and answer['Cache-Control'] == 'private, no-store'
    body = answer.json()
    assert body.keys() == {'read_at', 'cut', 'lines'} and body['cut'] is False
    assert [(line['level'], line['text']) for line in body['lines']] == [
        ('WARNING', '[workers.x] no login with password=[redacted]')]


def test_database_queries_are_never_shown(admin_client, tmp_path, monkeypatch):
    """#895: with SETHLANS_LOG_SQL=1 the log holds session keys; such a line goes with everything that belongs to it."""
    log = tmp_path / 'manager.log'
    start = '[2026-06-01 12:00:00] [DEBUG]'
    log.write_text(
        f"{start} [django.db.backends] (0.001) SELECT 1\nFROM django_session WHERE session_key = 'k3y'; args=('k3y',)\n"
        f"{start} [django.db.backends.schema] CREATE k3y\n{start} [django.db.backends_x] kept\n", encoding='utf-8')
    monkeypatch.setattr(log_actions, 'manager_log_path', lambda: log)

    lines = admin_client.get(URL).json()['lines']

    assert [line['text'] for line in lines] == ['[django.db.backends_x] kept']


def test_a_log_that_cannot_be_read_says_so(admin_client, tmp_path, monkeypatch):
    """#895: a plain sentence without a path, not a server error."""
    def refuse(path, **_options):
        raise PermissionError(13, 'denied', str(path))

    monkeypatch.setattr(log_actions, 'read_log', refuse)

    answer = admin_client.get(URL)

    assert answer.status_code == 503 and answer.json() == {
        'code': 'log_unreadable', 'detail': "The manager's log cannot be read just now."}

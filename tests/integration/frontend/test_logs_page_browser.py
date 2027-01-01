# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Logs page in a real browser against the real manager (#895)."""
from datetime import timedelta
from pathlib import Path

import pytest
from django.contrib.auth.models import User
from django.db.models import F
from django.utils import timezone
from playwright.sync_api import expect

from sethlans_manager.logging_config import LOGGING
from workers.models import Worker, WorkerLog

from . import _manager_worker_list_browser as lb

pytestmark = lb.needs_built_frontend
HOSTILE = '<img src=x onerror="window.__xss=1">'
REFRESH_MS = 10_000
MANAGER_LOG = f'''\
[2026-06-15 09:00:00] [INFO] [sethlans] Started
[2026-06-15 09:00:01] [WARNING] [sethlans] {'W' * 300}
[2026-06-15 09:00:02] [ERROR] [sethlans] No scene
Traceback: {HOSTILE}
'''


@pytest.fixture(scope='module')
def chromium():
    """This module's own Chromium (issue #277)."""
    with lb.own_chromium() as browser:
        yield browser


@pytest.fixture
def ui_page(chromium):
    context = chromium.new_context(viewport={'width': 1280, 'height': 800})
    yield context.new_page()
    context.close()


@pytest.fixture
def manager(monkeypatch, transactional_db, settings, tmp_path):
    monkeypatch.setenv('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')
    with lb.served_manager(settings, tmp_path) as base_url:
        yield base_url


def _lines(first, count=100):
    return [{'at': '2026-06-15T09:00:00Z', 'level': 'INFO', 'text': f'Line {n}'} for n in range(first, first + count)]


def _answer(worker, lines):
    """The machine's next heartbeat, and its answer to the request that came with it."""
    request = worker.beat(can_send_log=True)['log_request']
    worker.post('/api/heartbeat/log/', {'id': request['id'], 'lines': lines, 'cut': True})


def _texts(page):
    return page.locator('app-log-lines .text')


def test_a_machine_is_asked_and_a_reader_is_left_in_peace(manager, ui_page):
    """#895: from the machine's menu to its log; newer lines wait for a reader who is further up."""
    worker = lb.FakeWorker(manager, 'render-box')
    worker.beat(can_send_log=True)
    errors = lb.watch_page(ui_page)
    ui_page.clock.install()
    lb.open_worker_list(ui_page, manager)
    with ui_page.expect_response(lambda answer: answer.request.method == 'POST' and answer.url.endswith('/log/')) as asked:
        lb.choose(ui_page, 'render-box', 'Show its log')
    assert asked.value.status == 202
    expect(ui_page.get_by_role('combobox', name='Log of').locator('option:checked')).to_have_text('render-box')
    expect(ui_page.get_by_text('Waiting for this machine to send its log.')).to_be_visible()
    _answer(worker, _lines(1))
    ui_page.clock.fast_forward(REFRESH_MS / 2)
    expect(_texts(ui_page).last).to_be_in_viewport()
    expect(_texts(ui_page)).to_have_count(100)

    box = ui_page.get_by_role('region', name='Log')
    box.press('Home')
    expect(_texts(ui_page).first).to_be_in_viewport()
    WorkerLog.objects.update(requested_at=F('requested_at') - timedelta(minutes=1))
    with ui_page.expect_response(lambda answer: answer.request.method == 'POST' and answer.url.endswith('/log/')):
        ui_page.clock.fast_forward(REFRESH_MS)
    _answer(worker, _lines(51))
    ui_page.clock.fast_forward(REFRESH_MS / 2)
    show = ui_page.get_by_role('button', name='Show new lines')
    expect(show).to_be_visible()
    expect(_texts(ui_page).first).to_have_text('Line 1')
    expect(_texts(ui_page).first).to_be_in_viewport()
    show.press('Enter')
    expect(_texts(ui_page).last).to_have_text('Line 150')
    expect(_texts(ui_page).last).to_be_in_viewport()
    expect(box).to_be_focused()
    assert errors == []


def test_a_machine_that_cannot_answer(manager, ui_page):
    """#895: too old, then offline with the last copy and its age."""
    worker = lb.FakeWorker(manager, 'render-box')
    worker.beat()
    ui_page.clock.install()
    lb.log_in(ui_page, manager)
    ui_page.goto(f'{manager}/logs?machine={worker.row.uuid}')
    expect(ui_page.get_by_text('Update Sethlans on this machine to see its log.')).to_be_visible()
    hour_ago = timezone.now() - timedelta(hours=1)
    Worker.objects.update(last_seen=hour_ago)
    WorkerLog.objects.create(worker=worker.row, requested_at=hour_ago, received_at=hour_ago, lines=_lines(1, 2))
    ui_page.clock.fast_forward(REFRESH_MS)
    expect(ui_page.get_by_text('This machine is offline. These are the last lines it sent.')).to_be_visible()
    expect(ui_page.locator('.count')).to_contain_text('(1 h ago)')
    expect(_texts(ui_page)).to_have_text(['Line 1', 'Line 2'])


def test_the_managers_log_on_a_phone(manager, ui_page, monkeypatch, tmp_path):
    """#895: the choices survive a reload, text is only text, the file holds the lines shown, nothing leaves the page."""
    log = tmp_path / 'manager.log'
    log.write_text(MANAGER_LOG, encoding='utf-8')
    monkeypatch.setitem(LOGGING['handlers']['file'], 'filename', str(log))
    ui_page.set_viewport_size({'width': 360, 'height': 800})
    lb.log_in(ui_page, manager)
    ui_page.goto(f'{manager}/logs')
    expect(_texts(ui_page)).to_have_count(3)
    ui_page.get_by_role('combobox', name='Lines').select_option('Warnings and errors')
    expect(_texts(ui_page)).to_have_count(2)
    expect(ui_page.locator('app-log-lines .level')).to_have_text(['Warning', 'Error'])
    ui_page.reload()
    expect(_texts(ui_page)).to_have_count(2)
    expect(_texts(ui_page).last).to_contain_text(HOSTILE)
    assert ui_page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert ui_page.evaluate('window.__xss') is None
    ui_page.get_by_role('searchbox', name='Search these lines').fill('W' * 20)
    expect(_texts(ui_page)).to_have_count(1)
    with ui_page.expect_download() as download:
        ui_page.get_by_role('button', name='Download').click()
    assert download.value.suggested_filename == 'manager-log.txt'
    text = Path(download.value.path()).read_text(encoding='utf-8')
    assert 'WARNING' in text and 'W' * 300 in text and 'onerror' not in text


def test_the_page_is_for_admins(manager, ui_page):
    """#895: a person has no entry in the menu, and the address leads elsewhere."""
    User.objects.create_user('ana', password='ana-pw-3f9b2c')
    ui_page.goto(f'{manager}/login')
    ui_page.locator('input[formcontrolname=username]').fill('ana')
    ui_page.locator('input[formcontrolname=password]').fill('ana-pw-3f9b2c')
    ui_page.locator('button[type=submit]').click()
    ui_page.wait_for_url(f'{manager}/')
    expect(ui_page.get_by_role('link', name='Logs')).to_have_count(0)
    ui_page.goto(f'{manager}/logs')
    ui_page.wait_for_url(f'{manager}/')

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Machines page's "Add a machine" panel, the Home page's link to it and the alert bell in a real
browser (worker management: WM-KEY-1, WM-KEY-2, WM-KEY-3, WM-AL-5).

Chromium drives the built Angular app served by the real manager (see
``_manager_worker_list_browser``) over a WAL file database.
"""
import re

import pytest
from playwright.sync_api import expect

from workers import enrollment_key
from workers.constants_worker import NotificationKind
from workers.models import ManagerSettings, Notification, Worker

from tests.integration.manager.conftest import TEST_ENROLLMENT_KEY_CANONICAL

from . import _manager_worker_list_browser as lb

pytestmark = lb.needs_built_frontend

SUMMARY_PATH = '/api/manager/summary/'
PENDING_HOST = 'waiting-host'


@pytest.fixture(scope='module')
def chromium():
    with lb.own_chromium() as browser:
        yield browser


@pytest.fixture
def ui_page(chromium):
    context = chromium.new_context()
    yield context.new_page()
    context.close()


@pytest.fixture
def _orm_beside_playwright(monkeypatch):
    monkeypatch.setenv('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')


@pytest.fixture
def manager(_orm_beside_playwright, transactional_db, settings, tmp_path):
    """The served manager with a known enrollment key and the dashboard notice showing."""
    with lb.served_manager(settings, tmp_path) as base_url:
        ManagerSettings.objects.update_or_create(
            pk=1, defaults={'manager_id': '00000000-0000-0000-0000-0000000000c3',
                            'enrollment_key': TEST_ENROLLMENT_KEY_CANONICAL,
                            'enrollment_key_notice_dismissed': False})
        yield base_url


def test_key_panel_shows_the_key_of_the_summary(manager, ui_page):
    """WM-KEY-1, WM-KEY-2: the panel's key is the one /api/manager/summary/ answers, in display form."""
    lb.log_in(ui_page, manager)
    ui_page.goto(f'{manager}/workers')  # no machine at all: the panel is open by itself
    shown = enrollment_key.format_display(TEST_ENROLLMENT_KEY_CANONICAL)
    expect(ui_page.locator('#add-worker code.key')).to_have_text(shown)
    answer = ui_page.context.request.get(f'{manager}{SUMMARY_PATH}').json()
    assert answer['enrollment_key'] == shown


def test_regenerate_can_remove_the_workers_waiting_for_approval(manager, ui_page):
    """WM-KEY-1: Regenerate with the checkbox rotates the key and drops the pending row; an accepted
    worker stays. #341."""
    lb.FakeWorker(manager, PENDING_HOST, approval='pending')
    lb.FakeWorker(manager, 'accepted-host', approval='accepted')
    lb.open_worker_list(ui_page, manager)
    ui_page.get_by_role('button', name='Add a machine').click()
    key = ui_page.locator('#add-worker code.key')
    expect(key).to_have_text(re.compile(r'^(\w{4}-){3}\w{4}$'))  # loaded, so ``old`` is the real key
    old = key.inner_text()

    ui_page.locator('#add-worker button.regenerate-btn').click()
    ui_page.locator('mat-dialog-container mat-checkbox.remove-pending input').check()
    ui_page.locator('mat-dialog-container button.confirm-btn').click()
    expect(lb.worker_row(ui_page, PENDING_HOST)).to_have_count(0)
    expect(ui_page.locator('#add-worker code.key')).not_to_have_text(old)
    expect(ui_page.locator('#add-worker code.key')).to_have_text(re.compile(r'^(\w{4}-){3}\w{4}$'))
    expect(lb.worker_row(ui_page, 'accepted-host')).to_have_count(1)
    assert not Worker.objects.filter(hostname=PENDING_HOST).exists()
    assert Worker.objects.filter(hostname='accepted-host').exists()


def test_dashboard_link_lands_on_the_key_panel(manager, ui_page):
    """WM-KEY-3: the dashboard notice's "Add a machine" link opens /workers#add-worker with the panel in view."""
    lb.log_in(ui_page, manager)
    ui_page.locator('app-enrollment-key-notice a.add-worker-link').click()
    ui_page.wait_for_url(f'{manager}/workers#add-worker')
    expect(ui_page.locator('#add-worker')).to_be_in_viewport()


def test_bell_shows_unread_alert_with_worker_link_and_mark_all_read(manager, ui_page):
    """WM-AL-5: the bell counts an unread alert, lists it with the worker's name as a link to the
    Machines page, and Mark all read clears the count."""
    Notification.objects.create(kind=NotificationKind.WORKER_PENDING, worker_name=PENDING_HOST, link='/workers',
                                message=f'{PENDING_HOST} is waiting for approval')
    lb.log_in(ui_page, manager)
    bell = ui_page.locator('app-notification-bell button.bell-btn')
    expect(bell.locator('.unread-count')).to_have_text('1')

    bell.click()
    item = ui_page.locator('a.alert-item')
    expect(item.locator('.alert-name')).to_have_text(PENDING_HOST)
    expect(item).to_have_attribute('href', '/workers')
    ui_page.locator('button.mark-read-btn').click()
    expect(bell.locator('.unread-count')).to_have_count(0)
    assert Notification.objects.filter(acknowledged_at__isnull=True).count() == 0

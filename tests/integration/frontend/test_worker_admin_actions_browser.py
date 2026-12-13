# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Browser tests of the Workers page admin actions (worker management:
WM-ST-5, WM-ADM-1, WM-ADM-2, WM-ID-5).

Chromium drives the built Angular app served by the real manager (see
``_manager_worker_list_browser``); the admin presses the real buttons and
confirms the real dialogs. A non-admin login is not covered: the worker
list endpoint is admin-only, so a non-admin never reaches the page.
"""

import re

import pytest
from playwright.sync_api import expect

from sethlans_manager import runtime_state
from workers.models import Worker

from . import _manager_worker_list_browser as lb

pytestmark = lb.needs_built_frontend

HOST = 'actions-host'
MANAGER_ID = '11111111-2222-4333-8444-555555555555'
LOOPBACK = '127.0.0.1'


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
    """Allow ORM calls in the main thread beside this module's Playwright loop; before ``transactional_db``."""
    monkeypatch.setenv('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')


@pytest.fixture
def manager(_orm_beside_playwright, transactional_db, settings, tmp_path):
    with lb.served_manager(settings, tmp_path) as base_url:
        yield base_url


@pytest.fixture
def pending(manager, monkeypatch):
    """A worker that enrolled and awaits acceptance, with a token so it has a verify code."""
    monkeypatch.setattr(runtime_state, 'manager_id', MANAGER_ID)
    worker = lb.FakeWorker(manager, HOST, approval='pending')
    Worker.objects.filter(pk=worker.row.pk).update(enroll_ip=LOOPBACK)
    return worker


def _confirm(page):
    page.locator('mat-dialog-container button[mat-raised-button]').click()


def _status(page):
    return lb.worker_row(page, HOST).locator('mat-chip.status-chip')


def _stored(worker):
    row = Worker.objects.get(pk=worker.row.pk)
    return row.approval, row.disabled_at is not None


def test_pending_row_shows_verify_code_address_and_accept(pending, manager, ui_page):
    """WM-ST-5, WM-ID-5, WM-ADM-1: a pending row shows its status, verify code, address and Accept."""
    errors = lb.watch_page(ui_page)
    lb.open_worker_list(ui_page, manager)
    row = lb.worker_row(ui_page, HOST)
    expect(row.locator('.worker-name')).to_have_text(HOST)
    expect(row.locator('.worker-hostname')).to_have_text(HOST)
    expect(_status(ui_page)).to_have_text('Waiting for approval')
    expect(_status(ui_page)).to_have_class(re.compile(r'status-PENDING'))
    expect(row.locator('.verify-code')).to_have_text(re.compile(r'^[0-9A-Z]{8}$'))
    expect(row.locator('.enroll-ip')).to_have_text(LOOPBACK)
    expect(row.locator('button.accept-btn')).to_be_enabled()
    assert errors == []


def test_accept_disable_enable_and_remove_round_trip(pending, manager, ui_page):
    """WM-ADM-1, WM-ADM-2: Accept, Disable, Enable and Remove each confirm, reach the API and update the row."""
    errors = lb.watch_page(ui_page)
    lb.open_worker_list(ui_page, manager)
    row = lb.worker_row(ui_page, HOST)

    row.locator('button.accept-btn').click()
    _confirm(ui_page)
    expect(row.locator('button.accept-btn')).to_have_count(0)
    expect(row.locator('.verify-code')).to_have_count(0)
    expect(_status(ui_page)).not_to_have_text('Waiting for approval')
    assert _stored(pending) == ('accepted', False)

    row.locator('button.disable-btn').click()
    _confirm(ui_page)
    expect(_status(ui_page)).to_have_text('Disabled')
    expect(row.locator('button.enable-btn')).to_be_enabled()
    assert _stored(pending) == ('accepted', True)

    row.locator('button.enable-btn').click()
    _confirm(ui_page)
    expect(_status(ui_page)).not_to_have_text('Disabled')
    expect(row.locator('button.disable-btn')).to_be_enabled()
    assert _stored(pending) == ('accepted', False)

    row.locator('button.remove-btn').click()
    _confirm(ui_page)
    expect(row).to_have_count(0)
    assert not Worker.objects.filter(pk=pending.row.pk).exists()
    assert errors == []

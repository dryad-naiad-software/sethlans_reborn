# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Browser tests of the Machines page's admin actions (worker management:
WM-ST-5, WM-ADM-1, WM-ADM-2, WM-ID-5, WM-NM-7).

Chromium drives the built Angular app served by the real manager (see
``_manager_worker_list_browser``); the admin uses the real buttons and menus and
confirms the real dialogs. A non-admin login is not covered: the worker
list endpoint is admin-only, so a non-admin never reaches the page.
"""

import re

import pytest
from playwright.sync_api import expect
from rest_framework.authtoken.models import Token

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


def _confirm(page, button):
    page.locator('mat-dialog-container').get_by_role('button', name=button, exact=True).click()


def _state(page, name=HOST):
    return lb.worker_row(page, name).locator('.state')


def _stored(worker):
    row = Worker.objects.get(pk=worker.row.pk)
    return row.approval, row.disabled_at is not None


def test_a_machine_that_waits_shows_its_code_and_address(pending, manager, ui_page):
    """WM-ST-5, WM-ID-5, #878: on top in a box of its own with its code, its address, Accept and Refuse."""
    lb.FakeWorker(manager, 'a-first-by-name')
    errors = lb.watch_page(ui_page)
    lb.open_worker_list(ui_page, manager)
    expect(ui_page.locator('.machines h2')).to_have_text([f'New machine wants to join: {HOST}', 'a-first-by-name'])
    box = lb.worker_row(ui_page, HOST)
    expect(box.locator('.verify-code')).to_have_text(re.compile(r'^[0-9A-Z]{8}$'))
    expect(box.locator('.enroll-ip')).to_have_text(LOOPBACK)
    expect(box).to_contain_text('Accept only if the same code is shown on that machine.')
    expect(box.get_by_role('button', name=f'Accept {HOST}')).to_be_enabled()
    expect(ui_page.locator('.sentence')).to_have_text('0 of 1 are online, nothing is rendering.')
    assert errors == []


def test_accept_switch_off_and_on_and_remove_round_trip(pending, manager, ui_page):
    """WM-ADM-1, WM-ADM-2, #878: each asks first, reaches the API and shows on the card; the focus is never lost."""
    pending.beat(register=True)
    errors = lb.watch_page(ui_page)
    lb.open_worker_list(ui_page, manager)
    heading = ui_page.get_by_role('heading', name='Machines', exact=True)
    more = ui_page.get_by_role('button', name=f'More for {HOST}')

    ui_page.get_by_role('button', name=f'Accept {HOST}').press('Enter')
    _confirm(ui_page, 'Accept')
    expect(_state(ui_page)).to_have_text('Ready')
    expect(ui_page.locator('app-join-box')).to_have_count(0)
    expect(heading).to_be_focused()
    assert _stored(pending) == ('accepted', False)

    lb.choose(ui_page, HOST, 'Turn off for Sethlans')
    _confirm(ui_page, 'Turn off')
    expect(_state(ui_page)).to_have_text('Off for Sethlans')
    expect(more).to_be_focused()
    assert _stored(pending) == ('accepted', True)

    lb.choose(ui_page, HOST, 'Turn on for Sethlans')
    _confirm(ui_page, 'Turn on')
    expect(_state(ui_page)).to_have_text('Ready')
    assert _stored(pending) == ('accepted', False)

    lb.choose(ui_page, HOST, 'Remove')
    _confirm(ui_page, 'Remove')
    expect(lb.worker_row(ui_page, HOST)).to_have_count(0)
    expect(heading).to_be_focused()
    expect(ui_page.locator('.sentence')).to_have_text('No machines yet.')
    expect(ui_page.locator('#add-worker')).to_be_visible()  # the only thing left to do
    assert not Worker.objects.filter(pk=pending.row.pk).exists()
    assert errors == []


def test_refuse_asks_first_and_takes_the_machine_away(pending, manager, ui_page):
    """#878: Cancel keeps it and the place of the keyboard; Refuse deletes it."""
    lb.FakeWorker(manager, 'other-host')
    lb.open_worker_list(ui_page, manager)
    refuse = ui_page.get_by_role('button', name=f'Refuse {HOST}')
    refuse.press('Enter')
    _confirm(ui_page, 'Cancel')
    expect(refuse).to_be_focused()
    assert _stored(pending) == ('pending', False)

    refuse.press('Enter')
    _confirm(ui_page, 'Refuse')
    expect(lb.worker_row(ui_page, HOST)).to_have_count(0)
    expect(ui_page.get_by_role('heading', name='Machines', exact=True)).to_be_focused()
    assert not Worker.objects.filter(pk=pending.row.pk).exists()


def test_accept_names_the_verify_code_and_a_changed_code_is_refused(pending, manager, ui_page):
    """WM-ID-5, WM-ADM-1: the question names the code shown and sends it; when the machine enrolled again
    meanwhile the 409 text shows, nothing is accepted and the page shows the new code. #341."""
    lb.open_worker_list(ui_page, manager)
    box = lb.worker_row(ui_page, HOST)
    accept = box.get_by_role('button', name=f'Accept {HOST}')
    expect(box.locator('.verify-code')).not_to_have_text('')
    code = box.locator('.verify-code').inner_text()
    sent = []
    ui_page.on('request', lambda r: r.method == 'POST' and r.url.endswith('/accept/') and sent.append(r.post_data_json))

    Token.objects.filter(user=pending.row.user).delete()
    Token.objects.create(user=pending.row.user)
    accept.click()
    expect(ui_page.locator('mat-dialog-container')).to_contain_text(code)
    _confirm(ui_page, 'Accept')
    expect(ui_page.locator('simple-snack-bar')).to_contain_text('The verify code changed')
    expect(box.locator('.verify-code')).not_to_have_text(code)
    assert sent == [{'verify_code': code}]
    assert _stored(pending) == ('pending', False)

    new_code = box.locator('.verify-code').inner_text()
    accept.click()
    expect(ui_page.locator('mat-dialog-container')).to_contain_text(new_code)
    _confirm(ui_page, 'Accept')
    expect(ui_page.locator('app-join-box')).to_have_count(0)
    assert _stored(pending) == ('accepted', False)


def test_revoking_the_key_makes_the_machine_wait_without_a_code(manager, ui_page):
    """WM-ID-3, #878: from the menu; without a key there is no code, so Accept is off and says why."""
    worker = lb.FakeWorker(manager, HOST)
    ui_page.clock.install()
    lb.open_worker_list(ui_page, manager)
    lb.choose(ui_page, HOST, 'Revoke its key')
    _confirm(ui_page, 'Revoke key')
    ui_page.get_by_role('button', name=f'More for {HOST}').click()
    expect(ui_page.get_by_role('menuitem', name='Rename')).to_be_visible()
    expect(ui_page.get_by_role('menuitem', name='Revoke its key')).to_have_count(0)
    assert not Token.objects.filter(user=worker.row.user).exists()

    ui_page.keyboard.press('Escape')
    Worker.objects.filter(pk=worker.row.pk).update(approval='pending')
    lb.wait_for_list_poll(ui_page)
    expect(lb.worker_row(ui_page, HOST)).to_contain_text('It has no code yet.')
    expect(ui_page.get_by_role('button', name=f'Accept {HOST}')).to_be_disabled()


def test_rename_shows_a_taken_name_then_saves_a_free_one(pending, manager, ui_page):
    """WM-NM-7: the rename dialog stays open with the 409 text for a name another machine uses, then
    a free name closes it and the page shows the new name."""
    lb.FakeWorker(manager, 'other-host', approval='accepted')
    Worker.objects.filter(hostname='other-host').update(name='Taken Name', name_key='taken name')
    lb.open_worker_list(ui_page, manager)
    dialog = ui_page.locator('mat-dialog-container')

    lb.choose(ui_page, HOST, 'Rename')
    expect(dialog.locator('input')).to_have_value(HOST)  # the form's own first write is done
    dialog.locator('input').fill('Taken Name')
    dialog.locator('button.save-btn').click()
    expect(dialog.locator('.rename-error')).to_have_text('Another machine already uses this name.')
    assert Worker.objects.get(pk=pending.row.pk).name != 'Taken Name'

    dialog.locator('input').fill('Studio A')
    dialog.locator('button.save-btn').click()
    expect(dialog).to_have_count(0)
    expect(ui_page.locator('app-join-box h2')).to_have_text('New machine wants to join: Studio A')
    expect(ui_page.get_by_role('button', name='More for Studio A')).to_be_focused()
    assert Worker.objects.get(pk=pending.row.pk).name == 'Studio A'

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Signing in with the phone code, in a real browser against the real manager."""
import re

import pytest
from playwright.sync_api import expect

from workers.models import KnownComputer

from tests.integration.manager.accounts.helpers import PASSWORD, make_user
from tests.integration.manager.accounts.second_step_helpers import code_now, turn_on, wrong_code

from . import _manager_worker_list_browser as lb

pytestmark = lb.needs_built_frontend

PHONE = {'width': 390, 'height': 844}


@pytest.fixture(scope='module')
def chromium():
    """This module's own Chromium (issue #277)."""
    with lb.own_chromium() as browser:
        yield browser


@pytest.fixture
def ui_page(chromium):
    context = chromium.new_context(viewport=PHONE)
    yield context.new_page()
    context.close()


@pytest.fixture
def manager(monkeypatch, transactional_db, settings, tmp_path):
    monkeypatch.setenv('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')
    with lb.served_manager(settings, tmp_path) as base_url:
        yield base_url


def _send_password(page, base_url):
    page.goto(f'{base_url}/login?returnUrl=%2Fprojects')
    page.get_by_label('Username').fill('ana')
    page.get_by_label('Password').fill(PASSWORD)
    page.get_by_role('button', name='Sign in').click()


def test_signing_in_with_a_phone_code_and_then_on_a_remembered_computer(manager, ui_page):
    """A wrong code can be typed over at once; the right one opens the page asked for; the tick saves the next code."""
    ana = make_user('ana')
    turn_on(ana)
    _send_password(ui_page, manager)
    code = ui_page.get_by_label('6-digit code')
    expect(code).to_be_focused()
    assert ui_page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')

    ui_page.get_by_label('Do not ask on this computer for 30 days').check()
    code.focus()
    ui_page.keyboard.type(wrong_code())
    ui_page.keyboard.press('Enter')
    expect(ui_page.locator('.error')).to_have_text('That code is not right. Use the newest one from your phone.')
    expect(code).to_be_focused()
    ui_page.keyboard.type(code_now())  # the wrong one is selected
    ui_page.keyboard.press('Enter')
    ui_page.wait_for_url(f'{manager}/projects')
    assert KnownComputer.objects.filter(user=ana).count() == 1

    ui_page.context.clear_cookies(name='sessionid')
    _send_password(ui_page, manager)
    ui_page.wait_for_url(re.compile('/projects$'))


def test_signing_in_with_a_paper_code(manager, ui_page):
    """The way in without the phone, with small letters as people type them."""
    paper = turn_on(make_user('ana'))[0]
    _send_password(ui_page, manager)
    ui_page.get_by_role('button', name='Use a paper code instead').click()
    ui_page.get_by_label('Paper code').fill(paper.lower())
    ui_page.get_by_role('button', name='Sign in').click()
    ui_page.wait_for_url(f'{manager}/projects')

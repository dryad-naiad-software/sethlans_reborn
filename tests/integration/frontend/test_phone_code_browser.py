# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The phone code in a real browser against the real manager: turning it on, signing in with it, and its computers."""
import base64
import re
import time

import pytest
from playwright.sync_api import expect

from workers.models import KnownComputer, SecondStep
from workers.services.second_step import totp

from tests.integration.manager.accounts.helpers import PASSWORD, make_user
from tests.integration.manager.accounts.second_step_helpers import code_now, turn_on, wrong_code

from . import _manager_worker_list_browser as lb

pytestmark = lb.needs_built_frontend

PHONE = {'width': 390, 'height': 844}
WIDE = {'width': 1280, 'height': 900}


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


def _no_sideways_scrolling(page):
    return page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')


def _set_up(page, base_url):
    """Sign in without a code and go to the picture; returns the secret, read as a person types the key."""
    _send_password(page, base_url)
    page.wait_for_url(f'{base_url}/projects')
    if page.viewport_size == PHONE:
        page.get_by_role('button', name='Menu', exact=True).click()
    page.get_by_role('link', name='Account').click()
    page.get_by_role('button', name='Set up').click()
    page.get_by_role('dialog').get_by_label('Password').fill(PASSWORD)
    page.keyboard.press('Enter')
    key = ''.join(page.locator('.key').inner_text().split())
    return base64.b32decode(key)


def _code(secret, steps_ahead=0):
    """The code the phone shows; each works once, so the next use takes the one of the next half minute."""
    return totp.code_at(secret, totp.step_at(time.time()) + steps_ahead)


def test_turning_it_on_signing_out_and_in_and_forgetting_the_computer(manager, ui_page):
    """The paper codes stay until they are saved: Escape, a click beside them and "back" do not take them away."""
    ana = make_user('ana')
    ui_page.set_viewport_size(WIDE)
    secret = _set_up(ui_page, manager)
    expect(ui_page.get_by_role('img', name='Picture to scan')).to_be_visible()
    ui_page.get_by_label('6-digit code from the app').fill(_code(secret))
    ui_page.get_by_role('button', name='Turn on').click()
    codes = ui_page.locator('.codes li')
    expect(codes).to_have_count(10)
    assert SecondStep.objects.filter(user=ana).exists()

    ui_page.keyboard.press('Escape')
    ui_page.mouse.click(5, 5)
    ui_page.evaluate('history.back()')
    expect(ui_page).to_have_url(f'{manager}/account')
    done = ui_page.get_by_role('button', name='Done')
    expect(done).to_be_disabled()
    expect(codes).to_have_count(10)
    with ui_page.expect_download() as download:
        ui_page.get_by_role('button', name='Save as file').click()
    assert download.value.path().read_text(encoding='utf-8').split() == codes.all_inner_texts()
    ui_page.get_by_label('I have saved them').check()
    done.click()
    expect(ui_page.locator('app-phone-code .state')).to_contain_text('10 paper codes left.')
    expect(ui_page.get_by_role('heading', name='Phone code')).to_be_focused()

    ui_page.get_by_role('button', name='Sign out').click()
    ui_page.wait_for_url(re.compile('/login'))
    _send_password(ui_page, manager)
    ui_page.get_by_label('6-digit code').fill(_code(secret, steps_ahead=1))
    ui_page.get_by_label('Do not ask on this computer for 30 days').check()
    ui_page.get_by_role('button', name='Sign in').click()
    ui_page.wait_for_url(f'{manager}/projects')

    ui_page.goto(f'{manager}/account')
    expect(ui_page.locator('.computer .name')).to_contain_text('(this computer)')
    ui_page.get_by_role('button', name='Forget').click()
    expect(ui_page.locator('.computer')).to_have_count(0)
    assert not KnownComputer.objects.filter(user=ana).exists()


def test_turning_it_on_at_phone_width(manager, ui_page):
    """Nobody can scan their own screen: the link and the key come first. The paper codes fill the screen."""
    make_user('ana')
    secret = _set_up(ui_page, manager)
    link = ui_page.get_by_role('link', name='Open in the authenticator app')
    assert link.get_attribute('href').startswith('otpauth://totp/Sethlans%3Aana?secret=')
    expect(ui_page.get_by_role('img', name='Picture to scan')).to_have_count(0)
    assert _no_sideways_scrolling(ui_page)
    ui_page.get_by_label('6-digit code from the app').fill(_code(secret))
    ui_page.keyboard.press('Enter')
    expect(ui_page.locator('.codes li')).to_have_count(10)
    expect(ui_page.get_by_role('button', name='Done')).to_be_in_viewport(ratio=1)
    box = ui_page.locator('.mat-mdc-dialog-surface').bounding_box()
    assert (box['width'], box['height']) == (PHONE['width'], PHONE['height'])
    assert _no_sideways_scrolling(ui_page)


def test_signing_in_with_a_phone_code_and_then_on_a_remembered_computer(manager, ui_page):
    """A wrong code can be typed over at once; the right one opens the page asked for; the tick saves the next code."""
    ana = make_user('ana')
    turn_on(ana)
    _send_password(ui_page, manager)
    code = ui_page.get_by_label('6-digit code')
    expect(code).to_be_focused()
    assert _no_sideways_scrolling(ui_page)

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

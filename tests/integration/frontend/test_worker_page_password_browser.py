# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker's own page opened from another computer: closed until the page password is given, then everything.

Chromium drives the real worker WSGI app (``_worker_cards_browser``) as a visitor from the network; the real
password check and failure limit answer. On this same computer the page is open and asks only before a change.
"""
import pytest
from playwright.sync_api import expect

from sethlans_worker_agent.web_ui import auth

from . import _worker_cards_browser as ui

KEPT = "sessionStorage.getItem('workerUIPassword')"
NEW_PASSWORD = 'harbor-Violet-2741'


@pytest.fixture
def from_network(page, monkeypatch, mocker, tmp_path):
    with ui.served_worker_ui(page, monkeypatch, mocker, tmp_path, visitor=ui.ANOTHER_COMPUTER) as served:
        yield served


def _open_with(page, password):
    page.fill('#l-password', password)
    page.keyboard.press('Enter')


def test_from_another_computer_the_page_asks_first_and_then_shows_everything(page, from_network):
    """No name and no section before the password; Enter opens it, in the section of the address, and it stays open."""
    errors = ui.watch_page(page)
    asked = []
    page.on('request', lambda request: asked.append(request.url.split('/api/')[-1]))
    page.goto(f'{from_network[0]}/#cards')
    expect(page.locator('#sec-locked')).to_contain_text('Enter the page password to see what this machine is working on.')
    expect(page.locator('#l-state')).not_to_be_empty()
    expect(page.locator('#l-password')).to_be_focused()
    expect(page.locator('#sec-cards, #sec-machine, [data-section], #farm').locator('visible=true')).to_have_count(0)
    assert page.title() == 'Sethlans: this machine'
    assert not [path for path in asked if path.startswith(('cards', 'when'))]

    _open_with(page, 'a €-sign')  # a character no header can carry
    expect(page.locator('#l-error')).to_have_text('Wrong password. Try again.')
    _open_with(page, 'not-the-password')
    expect(page.locator('#l-error')).to_have_text('Wrong password. Try again.')
    expect(page.locator('#l-password')).to_be_focused()
    assert page.evaluate(KEPT) is None
    _open_with(page, ui.PASSWORD)

    expect(page.locator('#sec-locked')).to_be_hidden()
    expect(page.locator('#gc-form')).to_be_visible()
    expect(page.locator('#cards-title')).to_be_focused()
    expect(page.locator('#when-rule')).not_to_have_text('')
    page.reload()
    expect(page.locator('#gc-form')).to_be_visible()
    assert errors == []


def test_too_many_wrong_passwords_are_said_in_the_form(page, from_network):
    """The limit of the control actions holds here too; the page itself goes on without using it up."""
    page.goto(from_network[0])
    for _ in range(10):
        _open_with(page, 'wrong')
        expect(page.locator('#l-error')).to_have_text('Wrong password. Try again.')
        expect(page.locator('#l-open')).to_be_enabled()
    _open_with(page, ui.PASSWORD)
    expect(page.locator('#l-error')).to_contain_text('Too many wrong passwords')
    expect(page.locator('#error-banner')).to_be_hidden()


def test_a_password_changed_elsewhere_closes_the_page_and_keeps_what_was_typed(page, from_network):
    """One refused request, not one every 5 s; the new password opens the page as it was left."""
    page.clock.install()
    page.add_init_script(f"if (!{KEPT}) sessionStorage.setItem('workerUIPassword', {ui.PASSWORD!r})")
    page.goto(f'{from_network[0]}/#when')
    expect(page.locator('#when-form')).to_be_visible()
    if not page.locator('#when-idle').is_checked():
        page.locator('.when-switch', has_text='Only when nobody').click()
    page.fill('#when-minutes', '42')
    refused = []
    page.on('response', lambda response: response.status == 401 and refused.append(response.url))
    auth.set_password(NEW_PASSWORD)
    page.clock.fast_forward(5000)

    expect(page.locator('#l-error')).to_have_text('The page password was changed. Enter the new one.')
    expect(page.locator('#sec-when')).to_be_hidden()
    assert len(refused) == 1
    _open_with(page, NEW_PASSWORD)
    expect(page.locator('#when-minutes')).to_be_visible()
    expect(page.locator('#when-minutes')).to_have_value('42')


def test_with_no_password_set_the_page_says_how_to_set_one(page, from_network, monkeypatch):
    """From another computer there is nothing to enter; on this computer a banner says it."""
    monkeypatch.setattr(auth, 'current_hash', lambda: None)
    page.goto(from_network[0])
    expect(page.locator('#l-none')).to_contain_text('sethlans --reset-setup')
    expect(page.locator('#l-form')).to_be_hidden()

    ui.visit_from(page, ui.THIS_COMPUTER)
    page.reload()
    expect(page.locator('#pw-banner')).to_contain_text('No page password is set')
    expect(page.locator('#sec-machine')).to_be_visible()


def test_on_this_computer_the_password_is_asked_only_before_a_change(page, from_network):
    """A form in the page: Escape cancels and gives the focus back, Enter carries on with the change."""
    ui.visit_from(page, ui.THIS_COMPUTER)
    posts = ui.record_posts(page, '/api/control/pause')
    page.goto(from_network[0])
    page.click('#btn-pause')
    expect(page.locator('#ask-password')).to_be_focused()
    page.keyboard.press('Enter')
    expect(page.locator('#ask-error')).to_have_text('Enter the page password.')
    page.keyboard.press('Escape')
    expect(page.locator('#ask-modal')).to_be_hidden()
    expect(page.locator('#btn-pause')).to_be_focused()
    assert posts == []

    page.keyboard.press('Enter')
    page.fill('#ask-password', ui.PASSWORD)
    page.route('**/api/control/pause', lambda route: route.fulfill(json={'status': 'paused'}))
    with page.expect_request('**/api/control/pause'):
        page.keyboard.press('Enter')
    expect(page.locator('#ask-modal')).to_be_hidden()
    assert posts == [({}, f'Bearer {ui.PASSWORD}')]

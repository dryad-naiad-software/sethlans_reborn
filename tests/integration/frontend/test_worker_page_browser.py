# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker's own page in a real browser (#884): its sections, the state sentence, the "Now" rows and the menu.

Chromium drives ``/`` of the real worker WSGI app (``_worker_cards_browser``). ``GET /api/status`` is
answered by the real app and then given the fields a test needs.
"""
import re

import pytest
from playwright.sync_api import expect

from . import _worker_cards_browser as ui

CARD = 0  # the first card of ``ui.CARDS``


@pytest.fixture
def worker_ui(page, monkeypatch, mocker, tmp_path):
    with ui.served_worker_ui(page, monkeypatch, mocker, tmp_path) as served:
        yield served


def _fake_status(page, worker=None, **top):
    def handle(route):
        answer = route.fetch().json()
        answer['worker'].update(worker() if callable(worker) else worker or {})
        answer.update(top)
        route.fulfill(json=answer)

    page.route('**/api/status', handle)


def _open(page, base_url, address=''):
    errors = ui.watch_page(page)
    page.add_init_script(f"sessionStorage.setItem('workerUIPassword', {ui.PASSWORD!r})")
    page.goto(f'{base_url}/{address}')
    return errors


def test_sections_have_their_own_address_and_nothing_is_asked_from_outside(page, worker_ui):
    """#884: the menu moves between sections, Back works, every request goes to the worker itself."""
    base_url, _data_dir = worker_ui
    asked = []
    page.on('request', lambda request: asked.append(request.url))
    errors = _open(page, base_url)
    expect(page.locator('#w-state')).not_to_be_empty()

    page.click('[data-section="cards"]')
    expect(page.locator('#sec-cards')).to_be_visible()
    expect(page.locator('#sec-machine')).to_be_hidden()
    expect(page.locator('#gc-form')).to_be_visible()
    page.click('[data-section="details"]')
    expect(page.locator('#sec-details')).to_be_visible()
    expect(page.locator('[data-section="details"]')).to_have_attribute('aria-current', 'page')
    page.go_back()
    expect(page.locator('#sec-cards')).to_be_visible()
    page.locator('.skip-link').press('Enter')  # the content of the section shown, not another one
    expect(page.locator('#content')).to_be_focused()
    expect(page.locator('#sec-cards')).to_be_visible()
    page.evaluate('document.fonts.ready')

    assert asked and [url for url in asked if not url.startswith(base_url)] == []
    assert page.evaluate("document.fonts.check('27px \"Fjalla One\"')")
    assert errors == []  # a content security policy violation is a console error


@pytest.mark.parametrize('fields, jobs, sentence', [
    ({'registration_status': 'registered', 'paused': False}, [],
     'Connected to the farm. Rendering nothing right now.'),
    ({'registration_status': 'registered', 'paused': True}, [{'job_id': 4}],
     'Connected to the farm. Not taking new work. The render that is running will finish.'),
    ({'manager_answers': False, 'paused': False}, [],
     'The manager cannot be reached or does not accept this worker; the worker log says why.'),
    ({'manager_state': 'disabled', 'manager_state_text': 'Turned off for Sethlans on the manager'}, [],
     'Turned off for Sethlans on the manager.'),
])
def test_one_sentence_says_how_things_are(page, worker_ui, fields, jobs, sentence):
    """#884: the state in one sentence, and the button worded by what a pause does."""
    _fake_status(page, fields, active_jobs=jobs)
    _open(page, worker_ui[0])

    expect(page.locator('#w-state')).to_have_text(sentence)
    paused = fields.get('paused', False)
    expect(page.locator('#btn-resume' if paused else '#btn-pause')).to_have_text(
        'Take work again' if paused else 'Stop taking work')


def test_now_has_a_row_for_the_running_job_and_one_for_each_idle_ticked_card(page, worker_ui):
    """#884: what each card renders and since when; a card without a job says so."""
    base_url, data_dir = worker_ui
    ui.seed_choice(data_dir, [ui.record_of(CARD), ui.record_of(1)])
    job = {'job_id': 7, 'name': '<b>Frame</b> 156', 'renderer': 'BLENDER', 'render_engine': 'CYCLES',
           'device_used': 'GPU', 'gpu_cards': ui.key_of(CARD), 'start_time': '2026-01-02T09:42:00+00:00',
           'last_output_line': 'Sample 64/128'}
    _fake_status(page, active_jobs=[job])
    errors = _open(page, base_url)

    rows = page.locator('#now-rows > li')
    expect(rows).to_have_count(2)
    expect(rows.nth(0).locator('.row-name')).to_have_text(ui.CARDS[CARD][1])
    expect(rows.nth(0)).to_contain_text('<b>Frame</b> 156, job 7, Blender, CYCLES')
    expect(rows.nth(0)).to_contain_text('Sample 64/128')
    expect(rows.nth(0)).to_contain_text(re.compile('Rendering since '))
    expect(rows.nth(1)).to_contain_text(ui.CARDS[1][1])
    expect(rows.nth(1)).to_contain_text('No render')
    assert page.locator('#now-rows b').count() == 0
    assert errors == []


@pytest.mark.parametrize('manager_url, href', [
    ('https://farm.example:8080/api/', 'https://farm.example:8080/'),
    ('javascript:alert(1)', None),
    ('https://someone:secret@farm.example/api/', None),
])
def test_open_the_farm_only_for_a_web_address(page, worker_ui, manager_url, href):
    """#884: the link leads to the manager's page, and is not offered for anything a browser should not open."""
    _fake_status(page, {'manager_url': manager_url})
    _open(page, worker_ui[0])
    expect(page.locator('#w-manager')).to_have_text(manager_url)

    if href:
        expect(page.locator('#open-farm')).to_have_attribute('href', href)
        expect(page.locator('#open-farm')).to_have_attribute('rel', 'noopener noreferrer')
    else:
        expect(page.locator('#farm')).to_be_hidden()


def test_shut_down_asks_first_and_says_what_happens(page, worker_ui):
    """#884: nothing is sent when the question is answered with no."""
    _open(page, worker_ui[0])
    posts = ui.record_posts(page, '/api/control/shutdown')
    asked = []
    page.once('dialog', lambda dialog: (asked.append(dialog.message), dialog.dismiss()))
    page.click('#btn-more')
    page.click('#btn-shutdown')

    assert 'The computer keeps running' in asked[0] and 'handed back to the farm' in asked[0]
    assert posts == []


def test_change_password_from_the_menu(page, worker_ui):
    """#884: the form checks what is typed, sends the current password, and gives the focus back."""
    _open(page, worker_ui[0])
    sent = []

    def answer(route):
        sent.append((route.request.headers.get('authorization'), route.request.post_data_json))
        route.fulfill(json={'status': 'password_set'})

    page.route('**/api/control/set_password', answer)
    page.click('#btn-more')
    page.click('#btn-password')
    page.fill('#pw-current', 'old-password')
    page.fill('#pw-new', 'a-new-password')
    page.fill('#pw-confirm', 'another')
    page.keyboard.press('Enter')
    expect(page.locator('#pw-error')).to_have_text('Passwords do not match')
    page.fill('#pw-confirm', 'a-new-password')
    page.keyboard.press('Enter')

    expect(page.locator('#pw-modal')).to_be_hidden()
    expect(page.locator('#btn-more')).to_be_focused()
    assert sent == [('Bearer old-password', {'password': 'a-new-password'})]


def test_a_lost_worker_is_said_and_the_page_comes_back(page, worker_ui):
    """#884: a banner while the worker does not answer; it goes away by itself."""
    page.clock.install()
    _open(page, worker_ui[0])
    expect(page.locator('#w-state')).not_to_be_empty()
    page.route('**/api/status', lambda route: route.abort())
    page.clock.fast_forward(6000)
    expect(page.locator('#error-banner')).to_contain_text('cannot reach the worker')

    page.unroute('**/api/status')
    page.clock.fast_forward(6000)
    expect(page.locator('#error-banner')).to_be_hidden()


def test_the_choice_of_light_or_dark_is_kept(page, worker_ui):
    """#884: the switch of the web app, kept in this browser and applied at the next load."""
    _open(page, worker_ui[0])
    page.check('#theme input[value="dark"]', force=True)
    page.reload()

    expect(page.locator('#theme input[value="dark"]')).to_be_checked()
    assert page.evaluate('document.documentElement.style.colorScheme') == 'dark'


def test_on_a_phone_the_menu_opens_from_the_top_bar(page, worker_ui):
    """#884: a narrow screen has a bar with a menu button, and the page does not scroll sideways."""
    page.set_viewport_size({'width': 390, 'height': 800})
    _open(page, worker_ui[0])
    expect(page.locator('#menu')).to_be_hidden()
    page.click('#btn-menu')
    expect(page.locator('#btn-menu')).to_have_attribute('aria-expanded', 'true')
    page.click('[data-section="details"]')

    expect(page.locator('#menu')).to_be_hidden()
    expect(page.locator('#sec-details')).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')

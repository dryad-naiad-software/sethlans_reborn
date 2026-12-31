# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker's own page in a real browser (#884): the rows without a job, the menus, shutting down and the keyboard.

Set up as in ``test_worker_page_browser``.
"""
import re

import pytest
from playwright.sync_api import expect

from . import _worker_cards_browser as ui
from .test_worker_page_browser import CARD, _fake_status, _open


@pytest.fixture
def worker_ui(page, monkeypatch, mocker, tmp_path):
    with ui.served_worker_ui(page, monkeypatch, mocker, tmp_path) as served:
        yield served


@pytest.mark.parametrize('method, unreal, alloc, rows', [
    ('cpu', False, {}, [('Processor', 'No render'), (CARD, 'not used, the processor renders')]),
    ('cpu_gpu', False, {CARD: 'benchmark'}, [('Processor', 'No render'), (CARD, 'Speed test')]),
    ('cpu', True, {}, [('Processor', 'No render'), (CARD, 'No render')]),
])
def test_now_says_what_the_processor_and_each_card_do(page, worker_ui, method, unreal, alloc, rows):
    """#884: a machine that renders on the processor, and a speed test on a card."""
    base_url, data_dir = worker_ui
    ui.seed_choice(data_dir, [ui.record_of(CARD)], method=method)
    _fake_status(page, config={'compute_method': method, 'polling_interval': 5, 'heartbeat_interval': 30},
                 gpu_allocation={ui.key_of(key): value for key, value in alloc.items()})

    def cards(route):
        answer = route.fetch().json()
        answer.update(unreal_enabled=unreal, unreal_restart_needed=False)
        route.fulfill(json=answer)

    page.route('**/api/cards/', cards)
    _open(page, base_url)

    drawn = page.locator('#now-rows > li')
    expect(drawn.locator('.row-name')).to_have_text([ui.CARDS[n][1] if n == CARD else n for n, _text in rows])
    expect(drawn.locator('.now-head > span:last-child')).to_have_text([text for _name, text in rows])
    if 'benchmark' in alloc.values():
        expect(page.locator('#gpu-alloc tbody td')).to_have_text(
            [ui.CARDS[CARD][1] + ui.key_of(CARD), 'Speed test'])


def test_two_cards_of_one_name_are_told_apart(page, monkeypatch, mocker, tmp_path):
    """#884: equal names get their PCI address, in "Now" and in "Cards in use"."""
    twin = ui.CARDS[CARD][1]
    cards = (ui.CARDS[CARD], (ui.CARDS[1][0], twin, *ui.CARDS[1][2:]))
    with ui.served_worker_ui(page, monkeypatch, mocker, tmp_path, cards=cards) as (base_url, data_dir):
        ui.seed_choice(data_dir, [ui.record_of(CARD), ui.record_of(1)])
        _fake_status(page, gpu_allocation={ui.key_of(1): 7})
        _open(page, base_url)

        labelled = re.compile(re.escape(twin) + r' \(PCI ')
        expect(page.locator('#now-rows .row-name')).to_have_text([labelled, labelled])
        expect(page.locator('#gpu-alloc tbody td').first).to_contain_text(labelled)


@pytest.mark.parametrize('section', ['machine', 'details'])
def test_on_a_phone_a_menu_entry_closes_the_menu(page, worker_ui, section):
    """#884: also the entry of the section already shown."""
    page.set_viewport_size({'width': 390, 'height': 800})
    _open(page, worker_ui[0], f'#{section}')
    page.click('#btn-menu')
    page.click(f'[data-section="{section}"]')

    expect(page.locator('#menu')).to_be_hidden()
    expect(page.locator('#btn-menu')).to_have_attribute('aria-expanded', 'false')
    expect(page.locator(f'#sec-{section} h1')).to_be_focused()


def test_after_shut_down_the_page_waits_for_a_new_worker(page, worker_ui):
    """#884: it says the worker was shut down until one with another boot id answers."""
    page.clock.install()
    boot = {'boot_id': 'first'}
    _fake_status(page, lambda: dict(boot))
    _open(page, worker_ui[0])
    expect(page.locator('#w-state')).not_to_be_empty()
    said = page.locator('#w-state').text_content()
    page.route('**/api/control/shutdown', lambda route: route.fulfill(json={'status': 'shutting_down'}))
    page.once('dialog', lambda dialog: dialog.accept())
    page.click('#btn-more')
    page.click('#btn-shutdown')
    banner = page.locator('#error-banner')
    expect(banner).to_contain_text('The worker was shut down.')

    page.route('**/api/status', lambda route: route.abort())
    page.clock.fast_forward(6000)
    expect(page.locator('#w-state')).to_have_text(f'Last known: {said}')
    expect(banner).to_contain_text('The worker was shut down.')
    boot['boot_id'] = 'second'
    page.unroute('**/api/status')
    _fake_status(page, lambda: dict(boot))
    page.clock.fast_forward(6000)

    expect(banner).to_be_hidden()
    expect(page.locator('#w-state')).to_have_text(said)


def test_the_keyboard_keeps_its_place(page, worker_ui):
    """#884: the focus after a question and a refusal; Tab and Escape close what is open."""
    _fake_status(page, {'paused': False})
    _open(page, worker_ui[0])
    more, menu = page.locator('#btn-more'), page.locator('#more-menu')
    page.once('dialog', lambda dialog: dialog.dismiss())
    more.click()
    page.click('#btn-shutdown')
    expect(more).to_be_focused()

    page.route('**/api/control/pause', lambda route: route.fulfill(status=503, json={'error': 'Not saved.'}))
    page.click('#btn-pause')
    expect(page.locator('#w-pause-error')).to_have_text('Not saved.')
    expect(page.locator('#btn-pause')).to_be_focused()

    more.click()
    page.locator('#btn-shutdown').focus()
    page.keyboard.press('Tab')
    expect(menu).to_be_hidden()
    expect(more).to_have_attribute('aria-expanded', 'false')

    more.click()
    page.click('#btn-rename')
    page.keyboard.press('Escape')
    expect(page.locator('#rename-form')).to_be_hidden()
    expect(more).to_be_focused()


def test_a_name_refused_after_enter_leaves_the_focus_in_the_field(page, worker_ui):
    """#884: a refusal never moves somebody who is typing."""
    _fake_status(page, {'paused': False})
    page.route('**/api/control/rename',
               lambda route: route.fulfill(status=400, json={'error': 'That name is taken.'}))
    _open(page, worker_ui[0])
    page.click('#btn-more')
    page.click('#btn-rename')
    page.fill('#rename-input', 'Workstation')
    page.keyboard.press('Enter')

    expect(page.locator('#rename-error')).to_have_text('That name is taken.')
    expect(page.locator('#rename-input')).to_be_focused()

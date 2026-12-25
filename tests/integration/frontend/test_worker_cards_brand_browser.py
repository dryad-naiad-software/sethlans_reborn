# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The one-brand rule on the worker's card page in a real browser (unreal-render-per-card FR-PC-BR-4).

Chromium drives the settings page (``/``) of the real worker WSGI app
(``_worker_cards_browser``); the worker's own setup page is gone (setup-rebuild
FR-WK-7), setup sends its card choice through ``--setup-apply``. Once a card
is ticked, the boxes of cards of another brand are disabled with
"Not supported together with <brand> cards."; a card of unknown brand may be
ticked only on its own ("Not supported together with other cards."). A save of
a mixed choice (seeded the way a hand edit would leave it) reaches the real
``cards.store`` and its 400 answer (FR-PC-BR-2) is shown on the page.
"""

import re

import pytest
from playwright.sync_api import expect

from sethlans_worker_agent.cards.brand import MIXED_BRANDS_TEXT

from . import _worker_cards_browser as ui
from ._worker_cards_browser import CUDA_1, HIP_1, HIP_2, NO_FAMILY, XSS_CARD

UNKNOWN = len(ui.CARDS)
# The fake cards plus one with neither a vendor id nor a Blender backend: its brand is unknown.
CARDS_WITH_UNKNOWN = ui.CARDS + (('pci:0000:44:00.0', 'Card Of Unknown Brand', None, None, None),)
OTHER_CARDS_NOTE = 'Not supported together with other cards.'
MIXED_START, MIXED_END = MIXED_BRANDS_TEXT.split('{brands}')


def _note(brand):
    return f'Not supported together with {brand} cards.'


@pytest.fixture
def settings_ui(page, monkeypatch, mocker, tmp_path):
    with ui.served_worker_ui(page, monkeypatch, mocker, tmp_path) as served:
        yield served


@pytest.fixture
def settings_ui_unknown(page, monkeypatch, mocker, tmp_path):
    with ui.served_worker_ui(page, monkeypatch, mocker, tmp_path, cards=CARDS_WITH_UNKNOWN) as served:
        yield served


def _open_settings(page, base_url):
    errors = ui.watch_page(page)
    page.add_init_script(f"sessionStorage.setItem('workerUIPassword', {ui.PASSWORD!r})")
    page.goto(f'{base_url}/')
    page.wait_for_selector('#gc-form', state='visible')
    return errors


def _expect_rows(page, items_id, note_class, count, blocked):
    """Wait until every card row is enabled without a note, except ``blocked`` ({index: note})."""
    rows = page.locator(f'#{items_id} label')
    expect(rows).to_have_count(count)
    for index in range(count):
        box, note = rows.nth(index).locator('input'), rows.nth(index).locator(f'.{note_class}')
        expect(box).to_be_enabled(enabled=index not in blocked)
        if index in blocked:
            expect(note).to_be_visible()
            expect(note).to_have_text(blocked[index])
        else:
            expect(note).to_be_hidden()


def _check_one_brand(page, items, note_class):
    count = len(ui.CARDS)
    _expect_rows(page, items, note_class, count, {})
    ui.card_box(page, items, HIP_1).check()
    amd = _note('AMD')
    _expect_rows(page, items, note_class, count, {CUDA_1: amd, NO_FAMILY: amd, XSS_CARD: amd})
    ui.card_box(page, items, HIP_2).check()  # the same brand stays open
    ui.card_box(page, items, HIP_1).uncheck()
    ui.card_box(page, items, HIP_2).uncheck()
    _expect_rows(page, items, note_class, count, {})
    ui.card_box(page, items, NO_FAMILY).check()  # another vendor id: "PCI <vvvv>"
    other = _note('PCI 1a03')
    _expect_rows(page, items, note_class, count, {HIP_1: other, HIP_2: other, CUDA_1: other})
    assert page.locator(f'#{items} img').count() == 0 and page.evaluate('window.__xss') is None


def test_settings_ticking_one_brand_disables_the_other_brands(page, settings_ui):
    """One brand at a time (FR-PC-BR-4, #341)."""
    errors = _open_settings(page, settings_ui[0])
    _check_one_brand(page, 'gc-items', 'gc-brand')
    assert errors == []


def _check_unknown_brand(page, items, note_class):
    count = len(CARDS_WITH_UNKNOWN)
    ui.card_box(page, items, UNKNOWN).check()
    _expect_rows(page, items, note_class, count, {i: OTHER_CARDS_NOTE for i in range(UNKNOWN)})
    ui.card_box(page, items, UNKNOWN).uncheck()
    ui.card_box(page, items, CUDA_1).check()
    nvidia = _note('NVIDIA')
    _expect_rows(page, items, note_class, count,
                 {HIP_1: nvidia, HIP_2: nvidia, NO_FAMILY: nvidia, XSS_CARD: nvidia, UNKNOWN: OTHER_CARDS_NOTE})


def test_settings_a_card_of_unknown_brand_is_ticked_only_on_its_own(page, settings_ui_unknown):
    """Unknown brand alone (FR-PC-BR-4, #341)."""
    errors = _open_settings(page, settings_ui_unknown[0])
    _check_unknown_brand(page, 'gc-items', 'gc-brand')
    assert errors == []


def _expect_mixed_text(result):
    expect(result).to_have_text(re.compile(f'^{re.escape(MIXED_START)}.*{re.escape(MIXED_END)}$', re.S))
    expect(result).to_contain_text('AMD')
    expect(result).to_contain_text('NVIDIA')


def test_settings_shows_the_refusal_of_a_mixed_choice(page, settings_ui):
    """A hand-edited choice of two brands: the ticked boxes stay open to untick; Save shows the 400 text.
    #341."""
    base_url, data_dir = settings_ui
    ui.seed_choice(data_dir, [ui.record_of(HIP_1), ui.record_of(CUDA_1)], method='cpu')
    errors = _open_settings(page, base_url)
    ticked = [i in (HIP_1, CUDA_1) for i in range(len(ui.CARDS))]
    ui.expect_boxes(page, 'gc-items', [(t, t) for t in ticked])
    page.click('#gc-save')
    page.wait_for_function("document.getElementById('gc-result').textContent.indexOf('Graphics cards') === 0")
    _expect_mixed_text(page.locator('#gc-result'))
    assert ui.compute_section(data_dir)['revision'] == 1  # nothing saved
    ui.card_box(page, 'gc-items', CUDA_1).uncheck()
    expect(ui.card_box(page, 'gc-items', HIP_2)).to_be_enabled()
    expect(ui.card_box(page, 'gc-items', CUDA_1)).to_be_disabled()
    assert errors == []

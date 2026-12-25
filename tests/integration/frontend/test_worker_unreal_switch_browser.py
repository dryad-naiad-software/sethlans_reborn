# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Unreal switch in the worker settings page "Graphics Cards" section, in a real browser (card selection O14).

Chromium drives ``/`` of the real worker WSGI app after setup
(``_worker_cards_browser``): ``GET /api/cards/`` and the Bearer-checked
``POST /api/control/cards/unreal`` are the real handlers, and a save lands in
the real ``config.json`` (``unreal.enabled``, ``unreal_switch.KEY``). The
running value (``config_unreal.ENABLED``) is off unless a test says otherwise;
``SETHLANS_UNREAL_ENABLED`` is unset unless a test sets it.
"""

import pytest
from playwright.sync_api import expect

from sethlans_worker_agent import config_unreal, unreal_switch

from . import _worker_cards_browser as ui
from ._worker_cards_browser import CUDA_1

UNREAL_PATH = '/api/control/cards/unreal'
SAVED_TEXT = "Saved. The Unreal switch takes effect at the next worker start."
ENV_TEXT = "This switch is set by an environment variable on this worker."
RESTART_TEXT = "Restart the worker for this change to take effect."


@pytest.fixture
def worker_ui(page, monkeypatch, mocker, tmp_path):
    with ui.served_worker_ui(page, monkeypatch, mocker, tmp_path) as served:
        yield served


def _open_settings(page, base_url):
    errors = ui.watch_page(page)
    page.add_init_script(f"sessionStorage.setItem('workerUIPassword', {ui.PASSWORD!r})")
    page.goto(f'{base_url}/')
    page.wait_for_selector('#gc-unreal', state='visible')
    return errors


def _saved_switch(data_dir):
    """``unreal.enabled`` in ``config.json``, or ``None`` when it was never saved."""
    saved = ui.pages.config_json(data_dir)
    return None if saved is None else saved.get('unreal', {}).get('enabled')


def _flip(page):
    """Flip the switch the way a person does: its input is drawn as a slider, so click the label."""
    page.click('label[for=gc-unreal-on]')


def _wait_unreal_result(page, start):
    page.wait_for_function(f"document.getElementById('gc-unreal-result').textContent.indexOf({start!r}) === 0")


def test_switch_on_and_save_writes_config_json(page, worker_ui):
    """Saving the switch on writes it (#341)."""
    base_url, data_dir = worker_ui
    errors = _open_settings(page, base_url)
    posts = ui.record_posts(page, UNREAL_PATH)
    expect(page.locator('#gc-help')).to_have_text(ui.SETTINGS_HELP_TEXT)
    expect(page.locator('#gc-unreal-on')).not_to_be_checked()
    expect(page.locator('#gc-unreal-on')).to_be_enabled()
    expect(page.locator('#gc-unreal-save')).to_be_disabled()  # nothing changed yet
    expect(page.locator('#gc-unreal-restart')).to_be_hidden()
    expect(page.locator('#gc-unreal-env')).to_be_hidden()
    _flip(page)
    expect(page.locator('#gc-unreal-on')).to_be_checked()
    expect(page.locator('#gc-unreal-save')).to_be_enabled()
    page.click('#gc-unreal-save')
    _wait_unreal_result(page, 'Saved')
    expect(page.locator('#gc-unreal-result')).to_have_text(SAVED_TEXT)
    assert posts == [({'enabled': True}, f'Bearer {ui.PASSWORD}')]
    assert _saved_switch(data_dir) is True
    # Saved on, still off in the running worker: the restart line shows and the save is done.
    expect(page.locator('#gc-unreal-restart')).to_be_visible()
    expect(page.locator('#gc-unreal-restart')).to_have_text(RESTART_TEXT)
    expect(page.locator('#gc-unreal-on')).to_be_checked()
    expect(page.locator('#gc-unreal-save')).to_be_disabled()
    # The card choice is separate: the switch save leaves it alone and its result line empty.
    assert 'compute' not in ui.pages.config_json(data_dir) and page.inner_text('#gc-result') == ''
    assert errors == []


def test_switch_save_does_not_send_the_card_choice(page, worker_ui):
    """The card Save and the switch Save are separate: ticking a card is not sent by the switch save. #341."""
    base_url, data_dir = worker_ui
    errors = _open_settings(page, base_url)
    card_posts = ui.record_posts(page, '/api/control/cards')
    ui.card_box(page, 'gc-items', CUDA_1).check()
    _flip(page)
    page.click('#gc-unreal-save')
    _wait_unreal_result(page, 'Saved')
    assert card_posts == [] and 'compute' not in ui.pages.config_json(data_dir)
    assert ui.card_box(page, 'gc-items', CUDA_1).is_checked()  # the unsaved tick stays
    assert errors == []


def test_switch_set_by_environment_is_read_only(page, worker_ui, monkeypatch):
    """A variable makes the switch read-only (#341)."""
    base_url, data_dir = worker_ui
    monkeypatch.setenv(unreal_switch.ENV_VAR, 'true')
    errors = _open_settings(page, base_url)
    expect(page.locator('#gc-unreal-on')).to_be_checked()
    expect(page.locator('#gc-unreal-on')).to_be_disabled()
    expect(page.locator('#gc-unreal-env')).to_be_visible()
    expect(page.locator('#gc-unreal-env')).to_have_text(ENV_TEXT)
    expect(page.locator('#gc-unreal-save')).to_be_hidden()
    expect(page.locator('#gc-unreal-restart')).to_be_visible()
    expect(page.locator('#gc-unreal-restart')).to_have_text(RESTART_TEXT)  # on from the variable, off while running
    assert _saved_switch(data_dir) is None
    assert errors == []


def test_switch_refused_when_environment_set_after_load(page, worker_ui, monkeypatch):
    """A 409 shows the server's sentence and the page then shows the switch read-only. #341."""
    base_url, data_dir = worker_ui
    errors = _open_settings(page, base_url)
    _flip(page)
    monkeypatch.setenv(unreal_switch.ENV_VAR, 'false')
    page.click('#gc-unreal-save')
    _wait_unreal_result(page, 'This switch')
    expect(page.locator('#gc-unreal-result')).to_have_text(ENV_TEXT)
    page.wait_for_selector('#gc-unreal-env', state='visible')
    expect(page.locator('#gc-unreal-on')).to_be_disabled()
    expect(page.locator('#gc-unreal-on')).not_to_be_checked()
    assert _saved_switch(data_dir) is None
    assert errors == []


def test_restart_line_when_saved_value_differs_from_running(page, worker_ui, monkeypatch):
    """The restart line shows (#341)."""
    base_url, _data_dir = worker_ui
    monkeypatch.setattr(config_unreal, 'ENABLED', True)  # running on, nothing saved: the next start is off
    errors = _open_settings(page, base_url)
    expect(page.locator('#gc-unreal-on')).not_to_be_checked()
    expect(page.locator('#gc-unreal-restart')).to_be_visible()
    expect(page.locator('#gc-unreal-restart')).to_have_text(RESTART_TEXT)
    # The switch works from the keyboard.
    page.focus('#gc-unreal-on')
    page.keyboard.press('Space')
    expect(page.locator('#gc-unreal-on')).to_be_checked()
    expect(page.locator('#gc-unreal-save')).to_be_enabled()
    assert errors == []


def test_slow_poll_refreshes_restart_line_but_keeps_unsaved_switch(page, worker_ui, monkeypatch):
    """The slow poll keeps a flip (#341)."""
    base_url, _data_dir = worker_ui
    page.clock.install()
    errors = _open_settings(page, base_url)
    expect(page.locator('#gc-unreal-restart')).to_be_hidden()
    _flip(page)  # not saved
    monkeypatch.setattr(config_unreal, 'ENABLED', True)  # the saved value (off) now differs from the running one
    page.clock.fast_forward(16_000)
    page.wait_for_selector('#gc-unreal-restart', state='visible')
    # One-shot on purpose: the unsaved flip must be untouched now, not eventually.
    assert page.is_checked('#gc-unreal-on') and page.is_enabled('#gc-unreal-save')
    assert errors == []

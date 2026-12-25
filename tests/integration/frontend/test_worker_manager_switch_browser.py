# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The manager-changes switch and the "Last change from the manager" line in a real browser (card selection S2).

Chromium drives ``/`` of the real worker WSGI app (``_worker_cards_browser``):
``GET /api/cards/`` and the Bearer-checked ``POST /api/control/cards/manager-changes``
are the real handlers, and a save lands in the real ``config.json``
(``compute.allow_manager_changes``).
``SETHLANS_COMPUTE_ALLOW_MANAGER_CHANGES`` is unset unless a test sets it.
"""

import re

import pytest
from playwright.sync_api import expect

from sethlans_worker_agent import config_compute

from . import _worker_cards_browser as ui

SWITCH_PATH = '/api/control/cards/manager-changes'
SAVED_TEXT = "Saved. The manager's next graphics card change follows this switch."
ENV_TEXT = "This switch is set by an environment variable on this worker."
HELP_TEXT = "Alerts can still be dismissed from the manager."
XSS_REASON = '<img src=x onerror="window.__xss=3">'
REQUESTED_AT = '2026-11-19T08:00:00+00:00'


@pytest.fixture
def settings_ui(page, monkeypatch, mocker, tmp_path):
    with ui.served_worker_ui(page, monkeypatch, mocker, tmp_path) as served:
        yield served


def _open_settings(page, base_url):
    errors = ui.watch_page(page)
    page.add_init_script(f"sessionStorage.setItem('workerUIPassword', {ui.PASSWORD!r})")
    page.goto(f'{base_url}/')
    page.wait_for_selector('#gc-mgr', state='visible')
    return errors


def _saved_switch(data_dir):
    """``compute.allow_manager_changes`` in ``config.json``, or ``None`` when it was never saved."""
    compute = ui.compute_section(data_dir)
    return None if compute is None else compute.get('allow_manager_changes')


def _flip(page):
    """The input is drawn as a slider, so click the label the way a person does."""
    page.click('label[for=gc-mgr-on]')


def _record(result, *, reason='', requested_by='user id=7'):
    return {'id': 'fedcba9876543210fedcba9876543210', 'result': result,
            'code': 'applied' if result == 'applied' else 'not_allowed', 'reason': reason, 'revision': 0,
            'requested_by': requested_by, 'requested_at': REQUESTED_AT, 'finished_at': REQUESTED_AT}


def _local(page, iso):
    return page.evaluate(f'new Date({iso!r}).toLocaleString()')


def test_switch_off_and_save_writes_config_json(page, settings_ui):
    """Saving the switch off writes it (#341)."""
    base_url, data_dir = settings_ui
    errors = _open_settings(page, base_url)
    posts = ui.record_posts(page, SWITCH_PATH)
    expect(page.locator('#gc-mgr-help')).to_have_text(HELP_TEXT)
    expect(page.locator('#gc-mgr-on')).to_be_checked()
    expect(page.locator('#gc-mgr-on')).to_be_enabled()  # default on
    expect(page.locator('#gc-mgr-save')).to_be_disabled()
    expect(page.locator('#gc-mgr-env')).to_be_hidden()
    expect(page.locator('#gc-mgr-last')).to_be_hidden()
    _flip(page)
    expect(page.locator('#gc-mgr-save')).to_be_enabled()
    page.click('#gc-mgr-save')
    page.wait_for_function("document.getElementById('gc-mgr-result').textContent.indexOf('Saved') === 0")
    expect(page.locator('#gc-mgr-result')).to_have_text(SAVED_TEXT)
    assert posts == [({'allow': False}, f'Bearer {ui.PASSWORD}')]
    assert _saved_switch(data_dir) is False
    expect(page.locator('#gc-mgr-on')).not_to_be_checked()
    expect(page.locator('#gc-mgr-save')).to_be_disabled()
    # Separate from the card choice and the Unreal switch.
    assert page.inner_text('#gc-result') == '' and page.inner_text('#gc-unreal-result') == ''
    assert ui.compute_section(data_dir).get('revision', 0) == 0
    assert errors == []


def test_switch_set_by_environment_is_read_only(page, settings_ui, monkeypatch):
    """A variable makes the switch read-only (#341)."""
    base_url, data_dir = settings_ui
    monkeypatch.setenv(config_compute.ENV_ALLOW, 'false')
    errors = _open_settings(page, base_url)
    expect(page.locator('#gc-mgr-on')).not_to_be_checked()
    expect(page.locator('#gc-mgr-on')).to_be_disabled()
    expect(page.locator('#gc-mgr-env')).to_be_visible()
    expect(page.locator('#gc-mgr-env')).to_have_text(ENV_TEXT)
    expect(page.locator('#gc-mgr-save')).to_be_hidden()
    assert _saved_switch(data_dir) is None
    assert errors == []


def test_switch_refused_when_environment_set_after_load(page, settings_ui, monkeypatch):
    """A late variable refuses the save (#341)."""
    base_url, data_dir = settings_ui
    errors = _open_settings(page, base_url)
    _flip(page)
    monkeypatch.setenv(config_compute.ENV_ALLOW, 'true')
    page.click('#gc-mgr-save')
    page.wait_for_function("document.getElementById('gc-mgr-result').textContent.indexOf('This switch') === 0")
    expect(page.locator('#gc-mgr-result')).to_have_text(ENV_TEXT)
    page.wait_for_selector('#gc-mgr-env', state='visible')
    expect(page.locator('#gc-mgr-on')).to_be_disabled()
    expect(page.locator('#gc-mgr-on')).to_be_checked()
    assert _saved_switch(data_dir) is None
    assert errors == []


def test_last_change_line_applied(page, settings_ui):
    """The applied request is shown (#341)."""
    base_url, data_dir = settings_ui
    ui.pages.seed(data_dir, {'last_request': _record('applied')})
    errors = _open_settings(page, base_url)
    expected = f'Last change from the manager: applied, requested by user id=7 at {_local(page, REQUESTED_AT)}'
    expect(page.locator('#gc-mgr-last')).to_have_text(expected)
    assert errors == []


def test_last_change_line_refused_shows_reason_as_text(page, settings_ui):
    """The reason is put in with textContent; no requested_by means no "requested by" part. #341."""
    base_url, data_dir = settings_ui
    ui.pages.seed(data_dir, {'last_request': _record('refused', reason=XSS_REASON, requested_by=None)})
    errors = _open_settings(page, base_url)
    expected = f'Last change from the manager: refused: {XSS_REASON} at {_local(page, REQUESTED_AT)}'
    expect(page.locator('#gc-mgr-last')).to_have_text(expected)
    assert page.locator('#gc-mgr img').count() == 0
    assert page.evaluate('window.__xss') is None
    assert errors == []


def test_slow_poll_refreshes_line_and_read_only_state_but_keeps_unsaved_flip(page, settings_ui, monkeypatch):
    """The slow poll keeps a flip (#341)."""
    base_url, data_dir = settings_ui
    page.clock.install()
    errors = _open_settings(page, base_url)
    _flip(page)  # off, not saved
    ui.pages.seed(data_dir, {'last_request': _record('refused', reason='The switch is off.')})
    page.clock.fast_forward(16_000)
    page.wait_for_selector('#gc-mgr-last', state='visible')
    refused = 'Last change from the manager: refused: The switch is off, requested by user id=7 at '
    expect(page.locator('#gc-mgr-last')).to_have_text(re.compile(f'^{re.escape(refused)}'))
    # One-shot on purpose: the unsaved flip must be untouched now, not eventually.
    assert not page.is_checked('#gc-mgr-on') and page.is_enabled('#gc-mgr-save')  # the flip stays
    monkeypatch.setenv(config_compute.ENV_ALLOW, 'true')
    page.clock.fast_forward(16_000)
    page.wait_for_selector('#gc-mgr-env', state='visible')
    expect(page.locator('#gc-mgr-on')).to_be_checked()
    expect(page.locator('#gc-mgr-on')).to_be_disabled()  # the variable wins
    expect(page.locator('#gc-mgr-save')).to_be_hidden()
    assert errors == []

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker page pause, rename and manager state in a real browser (worker management).

Chromium drives ``/`` of the real worker WSGI app (``_worker_cards_browser``). ``GET /api/status`` is
answered by the real app and then given the worker fields a test needs; pause and resume are answered
by a small stateful stand-in so the process-wide pause flag is never touched. Rename's 400 is the real
handler's own message.
"""

import json

import pytest
from playwright.sync_api import expect

from . import _worker_cards_browser as ui

XSS = '<img src=x onerror="window.__xss=3">'
NAME_RULE = "A worker name has 1 to 63 characters"


@pytest.fixture
def worker_ui(page, monkeypatch, mocker, tmp_path):
    with ui.served_worker_ui(page, monkeypatch, mocker, tmp_path) as served:
        yield served


def _fake_status(page, fields):
    """Serve the real status with ``fields`` (a dict, or a callable returning one) merged into ``worker``."""
    def handle(route):
        answer = route.fetch().json()
        answer['worker'].update(fields() if callable(fields) else fields)
        route.fulfill(json=answer)

    page.route('**/api/status', handle)


def _open_rename(page):
    page.click('#btn-more')
    page.click('#btn-rename')


def _open(page, base_url):
    errors = ui.watch_page(page)
    page.add_init_script(f"sessionStorage.setItem('workerUIPassword', {ui.PASSWORD!r})")
    page.goto(f'{base_url}/')
    return errors


def test_pause_and_resume_post_with_password_and_badge_follows(page, worker_ui):
    """WM-PA-3: Pause and Resume send the page password and the badge follows."""
    base_url, _data_dir = worker_ui
    state = {'paused': False, 'hold': 'in_use'}  # hold stays stale: the page must follow paused only
    sent = []

    def control(route):
        request = route.request
        sent.append((request.url.rsplit('/', 1)[1], request.headers.get('authorization')))
        state['paused'] = request.url.endswith('/pause')
        route.fulfill(json={'status': 'paused' if state['paused'] else 'resumed'})

    page.route('**/api/control/pause', control)
    page.route('**/api/control/resume', control)
    _fake_status(page, lambda: dict(state))
    errors = _open(page, base_url)

    expect(page.locator('#w-state')).not_to_contain_text('Not taking')
    expect(page.locator('#btn-resume')).to_be_hidden()
    page.click('#btn-pause')
    expect(page.locator('#w-state')).to_contain_text('Not taking work.')
    expect(page.locator('#btn-pause')).to_be_hidden()
    expect(page.locator('#btn-resume')).to_be_focused()
    page.click('#btn-resume')
    expect(page.locator('#w-state')).not_to_contain_text('Not taking')
    expect(page.locator('#btn-pause')).to_be_focused()
    assert sent == [('pause', f'Bearer {ui.PASSWORD}'), ('resume', f'Bearer {ui.PASSWORD}')]
    assert errors == []


def test_pause_save_failure_shows_the_503_text(page, worker_ui):
    """WM-PA-3: a 503 from Pause shows its error text and the badge stays."""
    base_url, _data_dir = worker_ui
    text = 'The pause could not be saved; see the worker log.'
    page.route('**/api/control/pause', lambda route: route.fulfill(status=503, json={'error': text}))
    _fake_status(page, {'paused': False})
    _open(page, base_url)

    expect(page.locator('#w-name')).not_to_have_text('')
    page.click('#btn-pause')
    expect(page.locator('#w-pause-error')).to_have_text(text)
    expect(page.locator('#w-state')).not_to_contain_text('Not taking')


def test_wrong_password_drops_it_and_says_so(page, worker_ui):
    """WM-PA-3: a 401 drops the stored password and shows the retry text; the next try clears it."""
    base_url, _data_dir = worker_ui
    answers = [(401, {'error': 'Unauthorized'}), (200, {'status': 'paused'})]

    def control(route):
        status, body = answers.pop(0)
        route.fulfill(status=status, json=body)

    page.route('**/api/control/pause', control)
    _fake_status(page, {'paused': False})
    _open(page, base_url)
    expect(page.locator('#w-name')).not_to_have_text('')

    page.click('#btn-pause')
    expect(page.locator('#w-pause-error')).to_have_text('Wrong password. Try again.')
    assert page.evaluate("sessionStorage.getItem('workerUIPassword')") is None
    page.click('#btn-pause')
    page.fill('#ask-password', ui.PASSWORD)
    with page.expect_response('**/api/control/pause') as second:
        page.keyboard.press('Enter')
    assert second.value.status == 200
    expect(page.locator('#w-pause-error')).to_have_text('')
    expect(page.locator('#w-state')).not_to_contain_text('Not taking')


def test_rename_shows_the_400_message_as_it_comes_back(page, worker_ui):
    """WM-PA-6: the real handler's 400 text shows in the rename form."""
    base_url, _data_dir = worker_ui
    _open(page, base_url)
    posts = ui.record_posts(page, '/api/control/rename')

    _open_rename(page)
    page.fill('#rename-input', '...')
    page.click('#rename-save')
    expect(page.locator('#rename-error')).to_contain_text(NAME_RULE)
    assert posts == [({'name': '...'}, f'Bearer {ui.PASSWORD}')]
    expect(page.locator('#rename-form')).to_be_visible()
    # The error clears when the next attempt starts, before its answer comes back.
    held = []
    page.route('**/api/control/rename', lambda route: held.append(route))
    with page.expect_request('**/api/control/rename'):
        page.click('#rename-save')
    expect(page.locator('#rename-error')).to_have_text('')
    held[0].continue_()
    expect(page.locator('#rename-error')).to_contain_text(NAME_RULE)
    assert len(posts) == 2
    page.click('#rename-form button:has-text("Cancel")')
    expect(page.locator('#rename-error')).to_have_text('')
    expect(page.locator('#btn-more')).to_be_focused()


def test_rename_cancel_then_reopen_refills_current_name(page, worker_ui):
    """WM-PA-6: Cancel drops the typed text; reopening shows the current name."""
    base_url, _data_dir = worker_ui
    _fake_status(page, {'worker_name': 'current-name'})
    _open(page, base_url)
    expect(page.locator('#w-name')).to_have_text('current-name')
    _open_rename(page)
    page.fill('#rename-input', 'typed')
    page.click('#rename-form button:has-text("Cancel")')
    _open_rename(page)
    expect(page.locator('#rename-input')).to_have_value('current-name')
    expect(page.locator('#rename-input')).to_have_attribute('maxlength', '63')


def test_rename_save_is_disabled_while_the_request_waits(page, worker_ui):
    """WM-PA-6: Save cannot send two requests while one is in flight."""
    base_url, _data_dir = worker_ui
    held = []
    page.route('**/api/control/rename', lambda route: held.append(route))
    _fake_status(page, {'worker_name': 'a'})
    _open(page, base_url)
    expect(page.locator('#w-name')).to_have_text('a')
    _open_rename(page)
    page.fill('#rename-input', 'b')
    with page.expect_request('**/api/control/rename'):
        page.click('#rename-save')
    expect(page.locator('#rename-save')).to_be_disabled()
    held[0].fulfill(json={'status': 'ok', 'name': 'b', 'seq': 1})
    expect(page.locator('#rename-form')).to_be_hidden()
    expect(page.locator('#rename-save')).to_be_enabled()
    expect(page.locator('#btn-more')).to_be_focused()


def test_rename_success_shows_renaming_to_then_the_result(page, worker_ui):
    """WM-PA-6: a saved request shows "Renaming to <name>", then the manager's answer."""
    base_url, _data_dir = worker_ui
    state = {'renaming_to': None, 'name_result': None, 'worker_name': 'old-name'}

    def rename(route):
        state['renaming_to'] = json.loads(route.request.post_data)['name']
        route.fulfill(json={'status': 'ok', 'name': state['renaming_to'], 'seq': 1})

    page.route('**/api/control/rename', rename)
    _fake_status(page, lambda: dict(state))
    _open(page, base_url)

    expect(page.locator('#w-name')).to_have_text('old-name')
    _open_rename(page)
    page.fill('#rename-input', 'render-1')
    page.click('#rename-save')
    expect(page.locator('#w-renaming')).to_have_text('Renaming to render-1')
    expect(page.locator('#rename-form')).to_be_hidden()
    state.update(renaming_to=None, worker_name='render-1', name_result={'seq': 1, 'result': 'applied'})
    expect(page.locator('#w-renaming')).to_be_hidden(timeout=10000)
    expect(page.locator('#w-name')).to_have_text('render-1')
    expect(page.locator('#w-name-result')).to_contain_text('accepted')


@pytest.mark.parametrize('result, word', [('taken', 'already has it'), ('invalid', 'not valid'),
                                          ('stale', 'out of date')])
def test_rename_refusals_are_readable(page, worker_ui, result, word):
    """WM-PA-6: taken, invalid and stale answers read as sentences."""
    base_url, _data_dir = worker_ui
    _fake_status(page, {'name_result': {'seq': 2, 'result': result}, 'renaming_to': None})
    _open(page, base_url)
    expect(page.locator('#w-name-result')).to_contain_text(word)


def test_pending_state_shows_the_verify_code(page, worker_ui):
    """WM-PA-4: pending shows the state sentence and the verify code with its hint."""
    base_url, _data_dir = worker_ui
    _fake_status(page, {'manager_state': 'pending', 'verify_code': 'ABCD2345',
                        'manager_state_text': 'Waiting for approval on the manager'})
    _open(page, base_url)

    expect(page.locator('#w-state')).to_have_text('Waiting for approval on the manager.')
    expect(page.locator('#w-verify')).to_contain_text('Verify code: ABCD2345')
    expect(page.locator('#w-verify')).to_contain_text("manager's Machines page")


def test_no_state_line_when_text_is_null(page, worker_ui):
    """WM-PA-4: nothing shows for an accepted worker."""
    base_url, _data_dir = worker_ui
    _fake_status(page, {'manager_state': 'accepted', 'manager_state_text': None, 'verify_code': None})
    _open(page, base_url)
    expect(page.locator('#w-name')).not_to_have_text('')
    expect(page.locator('#w-state')).not_to_contain_text('approval')
    expect(page.locator('#w-verify')).to_be_hidden()


def test_markup_in_name_and_state_text_shows_as_text(page, worker_ui):
    """WM-PA-4, WM-PA-6: markup from the API is text, never HTML."""
    base_url, _data_dir = worker_ui
    _fake_status(page, {'worker_name': XSS, 'renaming_to': XSS, 'manager_state_text': XSS,
                        'manager_state': 'disabled'})
    errors = _open(page, base_url)

    expect(page.locator('#w-name')).to_have_text(XSS)
    expect(page.locator('#w-renaming')).to_have_text('Renaming to ' + XSS)
    expect(page.locator('#w-state')).to_contain_text(XSS)
    assert page.evaluate('window.__xss') is None
    assert page.locator('#w-name img, #w-state img, #w-renaming img').count() == 0
    assert errors == []

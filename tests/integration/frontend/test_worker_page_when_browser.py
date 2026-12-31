# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
"When to render" of the worker's own page in a real browser (#886).

Chromium drives ``/`` of the real worker WSGI app (``_worker_cards_browser``) with the real
``/api/when/`` handlers on the test's own ``config.json``; only what the computer's desktop tells is given.
"""
import datetime

import pytest
from playwright.sync_api import expect

from sethlans_worker_agent import config_store, idle_detection

from . import _worker_cards_browser as ui

MINUTES_KEY = 'idle_detection.idle_threshold_seconds'


@pytest.fixture
def worker_ui(page, monkeypatch, mocker, tmp_path):
    mocker.patch.object(idle_detection, 'machine_is_headless', return_value=False)
    mocker.patch.object(idle_detection, 'input_time_known', return_value=True)
    monkeypatch.delenv('SETHLANS_IDLE_DETECTION_ENABLED', raising=False)
    monkeypatch.delenv('SETHLANS_IDLE_DETECTION_IDLE_THRESHOLD_SECONDS', raising=False)
    with ui.served_worker_ui(page, monkeypatch, mocker, tmp_path) as served:
        yield served


def _open(page, base_url, password=ui.PASSWORD):
    errors = ui.watch_page(page)
    page.add_init_script(f"sessionStorage.setItem('workerUIPassword', {password!r})")
    page.goto(f'{base_url}/#when')
    expect(page.locator('#when-form')).to_be_visible()
    return errors


def _turn_on_hours(page):
    page.get_by_text('Only at certain hours').click()
    expect(page.get_by_role('switch', name='Only at certain hours')).to_be_checked()


def test_only_what_was_changed_is_sent_and_typed_values_survive_a_refresh(page, worker_ui):
    """#886: minutes that are a fraction stay as they are; another page's change is not undone."""
    config_store.set(MINUTES_KEY, 90)
    page.clock.install()
    errors = _open(page, worker_ui[0])
    posts = ui.record_posts(page, '/api/control/when')
    save = page.locator('#when-save')
    expect(page.locator('#when-minutes')).to_have_value('1.5')
    expect(save).to_be_disabled()
    page.fill('#when-minutes', '3')
    page.fill('#when-minutes', '1.5')  # put back
    expect(save).to_be_disabled()

    _turn_on_hours(page)
    page.fill('#when-from', '20:00')
    page.fill('#when-to', '07:00')
    expect(page.locator('#when-night')).to_have_text('Until 07:00 the next morning.')
    config_store.set('idle_detection.enabled', False)  # changed elsewhere meanwhile
    page.clock.fast_forward(61000)
    expect(page.locator('#when-idle')).not_to_be_checked()
    expect(page.locator('#when-from')).to_have_value('20:00')
    save.click()

    expect(page.locator('#when-result')).to_have_text('Saved.')
    expect(page.locator('#when-result')).to_be_focused()
    expect(save).to_be_disabled()
    assert posts == [({'hours_enabled': True, 'hours_from': '20:00', 'hours_to': '07:00'}, f'Bearer {ui.PASSWORD}')]
    assert config_store.get(MINUTES_KEY) == 90
    expect(page.locator('#when-rule')).to_contain_text('Only from 20:00 to 07:00')
    assert errors == []


def test_a_refusal_keeps_what_was_typed_and_says_it_at_the_field(page, worker_ui):
    """#886: the worker's sentence, in the field's words."""
    _open(page, worker_ui[0])
    page.fill('#when-minutes', '0')
    page.click('#when-save')

    expect(page.locator('#when-idle-error')).to_have_text('Minutes must be a whole number from 1 to 1440.')
    expect(page.locator('#when-minutes')).to_have_value('0')
    expect(page.locator('#when-save')).to_be_focused()
    expect(page.locator('#when-save')).to_be_enabled()

    page.locator('#when-minutes').press('Enter')
    expect(page.locator('#when-idle-error')).not_to_be_empty()
    expect(page.locator('#when-save')).to_be_enabled()  # the second refusal is in
    expect(page.locator('#when-minutes')).to_be_focused()


def test_whole_days_are_one_tick_box(page, worker_ui):
    """#886: "All day" saves equal times and hides the two time fields."""
    _open(page, worker_ui[0])
    posts = ui.record_posts(page, '/api/control/when')
    _turn_on_hours(page)
    page.check('#when-all-day')
    expect(page.locator('#when-times')).to_be_hidden()
    page.click('#when-save')

    expect(page.locator('#when-result')).to_have_text('Saved.')
    assert posts[0][0] == {'hours_enabled': True, 'hours_from': '00:00', 'hours_to': '00:00'}
    expect(page.locator('#when-all-day')).to_be_checked()
    expect(page.locator('#when-rule')).to_contain_text('All day, every day')


def test_days_are_chosen_with_the_keyboard(page, worker_ui):
    """#886: each day is a tick box with its full name."""
    _open(page, worker_ui[0])
    posts = ui.record_posts(page, '/api/control/when')
    _turn_on_hours(page)
    page.check('#when-all-day')
    page.get_by_role('checkbox', name='Saturday').focus()
    page.keyboard.press('Space')
    page.keyboard.press('Tab')
    page.keyboard.press('Space')
    expect(page.get_by_role('checkbox', name='Sunday')).not_to_be_checked()
    page.click('#when-save')

    expect(page.locator('#when-result')).to_have_text('Saved.')
    assert posts[0][0]['hours_days'] == ['mon', 'tue', 'wed', 'thu', 'fri']
    expect(page.locator('#when-rule')).to_contain_text('Monday to Friday')


def test_a_value_of_an_environment_variable_is_shown_fixed(page, worker_ui, monkeypatch):
    """#886: it cannot be changed here, and the page says why."""
    monkeypatch.setenv('SETHLANS_IDLE_DETECTION_IDLE_THRESHOLD_SECONDS', '600')
    _open(page, worker_ui[0])

    expect(page.locator('#when-minutes')).to_be_disabled()
    expect(page.locator('#when-minutes')).to_have_value('10')
    expect(page.locator('[data-fixed="idle_minutes"]')).to_have_text(
        'Set by an environment variable of this worker, so it cannot be changed here.')
    expect(page.locator('#when-idle')).to_be_enabled()
    expect(page.locator('[data-fixed="idle_detection"]')).to_be_hidden()


def test_a_value_that_became_fixed_is_shown_as_the_workers(page, worker_ui, monkeypatch):
    """#886: the worker was restarted with the variable while the page was open; the form does not stick."""
    _open(page, worker_ui[0])
    page.fill('#when-minutes', '34')
    monkeypatch.setenv('SETHLANS_IDLE_DETECTION_IDLE_THRESHOLD_SECONDS', '600')
    page.click('#when-save')

    expect(page.locator('#when-title')).to_be_focused()
    expect(page.locator('#when-error')).to_have_text(
        'Nothing was saved: idle minutes can only be changed in the environment variables of this worker.')
    expect(page.locator('#when-minutes')).to_have_value('10')
    expect(page.locator('#when-minutes')).to_be_disabled()
    expect(page.locator('#when-save')).to_be_disabled()


@pytest.mark.parametrize('start, end, line', [
    ('09:00', '09:00', 'The same time twice means all day.'),
    ('22:00', '00:00', 'Until midnight.'),
])
def test_equal_times_and_midnight_are_said_before_saving(page, worker_ui, start, end, line):
    """#886: two equal times become "All day"; midnight is not "the next morning"."""
    _open(page, worker_ui[0])
    _turn_on_hours(page)
    page.fill('#when-from', start)
    page.fill('#when-to', end)

    expect(page.locator('#when-night')).to_have_text(line)
    page.check('#when-override')
    expect(page.locator('#when-idle-back')).to_be_hidden()


def test_refusals_stand_at_the_hours_and_go_when_something_is_changed(page, worker_ui):
    """#886: hours without times, and no day chosen."""
    _open(page, worker_ui[0])
    _turn_on_hours(page)
    error = page.locator('#when-hours-error')
    page.click('#when-save')
    expect(error).to_have_text('Say from when until when this machine may render.')

    for day in ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'):
        page.get_by_role('checkbox', name=day).click()
    expect(error).to_be_empty()
    page.click('#when-save')
    expect(error).to_have_text('Choose at least one day.')
    page.get_by_role('checkbox', name='Monday').click()
    expect(error).to_be_empty()


def test_without_a_desktop_the_page_says_it_does_not_wait(page, worker_ui, mocker):
    """#886: the note of the worker, at the switch."""
    mocker.patch.object(idle_detection, 'machine_is_headless', return_value=True)
    _open(page, worker_ui[0])

    expect(page.locator('#when-idle-note')).to_contain_text('has no desktop')
    expect(page.locator('#when-rule')).to_have_text('Renders at any time.')


def test_this_machine_names_the_hours_while_outside_them(page, worker_ui):
    """#886: the state sentence says until when; the rules are asked for once a minute."""
    tomorrow = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'][(datetime.date.today().weekday() + 1) % 7]
    config_store.set_many([('scheduling.claim_window.enabled', True), ('scheduling.claim_window.days', [tomorrow]),
                           ('scheduling.claim_window.start', '00:00'), ('scheduling.claim_window.end', '00:00')])
    asked = []
    page.on('request', lambda request: request.url.endswith('/api/when/') and asked.append(request.url))

    def status(route):
        answer = route.fetch().json()
        answer['worker'].update(registration_status='registered', paused=False, manager_answers=True)
        route.fulfill(json=answer)

    page.route('**/api/status', status)
    page.goto(f'{worker_ui[0]}/')

    expect(page.locator('#w-state')).to_have_text('Connected to the farm. Outside its hours until tomorrow 00:00.')
    assert len(asked) == 1

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The setup page in a browser against real setup mode.

Setup mode (``run_manager --setup``) serves the built page and runs a fake
worker program (``_setup_page_browser``); every page is at phone width.
No database is used, so pytest-playwright's session ``browser`` is used (a
module's own Playwright cannot start while that one's loop runs).
One test per behaviour: the token step, the three ways through the steps, the
closed section "More settings", a refusal, Back and a reload, submit and finish
page, and the phone layout.
"""
import configparser
import re

import pytest
from playwright.sync_api import expect

from sethlans_manager.setup_mode.worker_form import default_worker_name
from tests.integration.manager.setup_mode.conftest import data_root  # noqa: F401
from tests.integration.manager.setup_mode.setup_process import EXIT_SAVED

from . import _setup_page_browser as sp
from ._manager_worker_list_browser import needs_built_frontend

pytestmark = needs_built_frontend
EXIT_WAIT_S = 30
KEY_REFUSED = 'ABCD-EFGH-JKMN-PQRS'
KEY_ACCEPTED = '2345-6789-ABCD-EFGH'


@pytest.fixture(scope='module')
def reader(tmp_path_factory):
    """One setup process for the tests that never submit."""
    with sp.setup_server(tmp_path_factory.mktemp('setup-reader')) as (proc, _fake):
        yield proc


def _saved_mode(proc) -> str:
    assert proc.wait(timeout=EXIT_WAIT_S) == EXIT_SAVED, proc.output()
    parser = configparser.RawConfigParser(interpolation=None)
    parser.read(proc.ini_path, encoding='utf-8')
    return parser.get('setup', 'mode')


def _switch(page, name: str):
    return page.get_by_role('switch', name=re.compile(re.escape(name)))


def test_token_step_refuses_a_wrong_token_and_loads_the_form(browser, reader):
    """FR-SEC-1, FR-WZ-10: a wrong token shows the server's error; the right one shows the
    loading state while the form is read, then the first step."""
    with sp.phone_page(browser) as page:
        page.goto(sp.setup_url(reader))
        sp.enter_token(page, 'not-the-setup-token')
        expect(page.locator('app-setup-token .setup-error')).to_be_visible()
        expect(sp.heading(page, sp.FIRST_STEP)).to_have_count(0)

        held = []
        page.route('**/api/setup/form/', lambda route: held.append(route))
        with page.expect_request(lambda request: request.url.endswith('/api/setup/form/')):
            sp.enter_token(page, reader.token)
        expect(page.get_by_text('Looking at this computer')).to_be_visible()
        assert held, 'the form request was not held'
        held[0].continue_()
        expect(sp.heading(page, sp.FIRST_STEP)).to_be_visible(timeout=sp.FORM_WAIT_MS)
        expect(page.get_by_text('Looking at this computer')).to_have_count(0)


def test_only_manage_in_steps_and_restarting_finish(browser, tmp_path, data_root):  # noqa: F811
    """#882, FR-WZ-8: a computer that only manages is asked for no cards and no page password;
    the submit writes sethlans.ini and the page shows the restart."""
    with sp.setup_server(tmp_path) as (proc, fake), sp.phone_page(browser) as page:
        sp.open_form(page, proc)
        sp.choose(page, 'Only manage')
        expect(page.get_by_role('list', name='Steps').get_by_role('listitem')).to_have_count(3)
        sp.next_step(page, 'Your account')
        expect(page.get_by_label("Use the same password")).to_have_count(0)
        sp.fill_admin(page)
        sp.last_step_with_folder(page, data_root)
        sp.save(page)
        expect(page.get_by_text('Sethlans is restarting')).to_be_visible(timeout=sp.SUBMIT_WAIT_MS)
        assert _saved_mode(proc) == 'manager'
        assert fake.applied() == []


def test_manage_and_render_in_steps_sends_the_switches_and_one_password(browser, tmp_path, data_root):  # noqa: F811
    """#882, FR-WK-2, FR-SEC-6: no card is on at first; the switches are what --setup-apply gets;
    the ticked "same password" sends the admin's for the page, and no log has it. WM-NM-5: the
    payload carries the prefilled name (the form's own default, which depends on the host)."""
    with sp.setup_server(tmp_path) as (proc, fake), sp.phone_page(browser) as page:
        sp.open_form(page, proc)
        sp.next_step(page, 'What may Sethlans render with?')
        card_a, card_b, processor = (_switch(page, name) for name in (sp.CARD_A['name'], sp.CARD_B['name'], 'Processor'))
        expect(card_a).not_to_be_checked()
        expect(card_b).not_to_be_checked()
        expect(processor).to_be_checked()
        together = page.get_by_role('radio', name='All on one picture')

        hint = page.get_by_text('2 graphics cards were found but are off.')
        expect(hint).to_be_visible()
        processor.click()
        page.get_by_role('button', name='Next:').click()
        expect(page.get_by_text('Turn on a card or the processor.')).to_be_visible()
        card_a.click()
        expect(hint).to_have_count(0)
        expect(together).to_have_count(0)
        card_b.click()
        together.check()
        sp.next_step(page, 'Your account')
        expect(page.get_by_label("Use the same password for this computer's page")).to_be_checked()
        sp.fill_admin(page)
        sp.last_step_with_folder(page, data_root)
        sp.save(page)
        expect(page.get_by_text('Sethlans is restarting')).to_be_visible(timeout=sp.SUBMIT_WAIT_MS)

        assert _saved_mode(proc) == 'manager_worker'
        [payload] = fake.applied()
        assert payload == {'compute': 'gpu', 'cards': [sp.CARD_A['address'], sp.CARD_B['address']],
                           'combine': True, 'unreal_enabled': False, 'ui_password': sp.ADMIN_PASSWORD,
                           'name': default_worker_name({})}
        assert sp.ADMIN_PASSWORD not in sp.logs_and_console(proc)


def test_only_render_in_steps_after_a_refused_key(browser, tmp_path, data_root):  # noqa: F811
    """#882, FR-RS-3, FR-WZ-8, FR-WZ-2: the found managers show name, host, id and port; a refused
    key opens its step with the message and the focus at the field, and a second submit is taken;
    the finish page shows the manager's name, id and fingerprint and that the page is done,
    with the focus on its heading."""
    answers = ((1, sp.INVALID_KEY), (0, sp.ENROLLED))
    with sp.setup_server(tmp_path, answers) as (proc, fake), sp.phone_page(browser) as page:
        sp.open_form(page, proc)
        sp.choose(page, 'Only render')
        sp.next_step(page, 'Which manager does it work for?')
        found = page.locator('.managers label', has_text=sp.FARM['name'])
        for text in (f"{sp.FARM['host']}, port {sp.FARM['port']}", sp.FARM['manager_id']):
            expect(found).to_contain_text(text)
        sp.choose(page, sp.FARM['name'])
        key = page.get_by_label('Enrollment key')
        key.fill(KEY_REFUSED)
        sp.next_step(page, 'What may Sethlans render with?')
        sp.next_step(page, "A password for this computer's page")
        sp.fill_page_password(page)
        sp.last_step_with_folder(page, data_root)
        sp.save(page)

        expect(key).to_be_focused(timeout=sp.SUBMIT_WAIT_MS)
        expect(page.locator('app-setup-field-errors .setup-error')).to_have_text(sp.INVALID_KEY['message'])
        expect(key).to_have_accessible_description(re.compile(re.escape(sp.INVALID_KEY['message'])))
        key.fill(KEY_ACCEPTED)
        page.get_by_role('button', name='Check and finish').click()
        sp.save(page)
        finish = page.locator('app-setup-finish')
        expect(finish).to_contain_text(f"This computer has joined {sp.FARM['name']}.", timeout=sp.SUBMIT_WAIT_MS)
        expect(sp.heading(page, 'Setup is saved')).to_be_focused()
        for text in (sp.FARM['manager_id'], sp.FINGERPRINT, 'You can close this tab'):
            expect(finish).to_contain_text(text)

        assert _saved_mode(proc) == 'worker'
        refused, accepted = fake.applied()
        assert refused['enrollment_key'] == KEY_REFUSED.replace('-', '')
        assert accepted['enrollment_key'] == KEY_ACCEPTED.replace('-', '')
        assert accepted['manager_url'] == f"https://{sp.FARM['ip']}:{sp.FARM['port']}"
        assert accepted['manager_name'] == sp.FARM['name']
        assert accepted['ui_password'] == sp.WORKER_PASSWORD


def test_more_settings_are_folded_away_and_open_for_a_refused_one(browser, tmp_path, data_root):  # noqa: F811
    """#936: there is one way through setup; the last step's section is closed, opens with the
    keyboard, names a changed value once it is closed again, and opens by itself with the message
    and the focus at a refused field; what it holds is what is saved."""
    with sp.setup_server(tmp_path) as (proc, fake), sp.phone_page(browser) as page:
        sp.open_form(page, proc)
        expect(page.get_by_role('button', name='Advanced mode')).to_have_count(0)
        sp.next_step(page, 'What may Sethlans render with?')
        sp.next_step(page, 'Your account')
        sp.fill_admin(page)
        page.get_by_label("Use the same password for this computer's page").uncheck()
        sp.fill_page_password(page)
        sp.last_step(page)
        more, folder = sp.more_settings(page), page.get_by_label('Data folder')
        expect(folder).to_be_hidden()
        more.locator('summary').press('Enter')
        page.get_by_label('Name of this computer in Sethlans').fill('attic-pc')
        folder.fill('not/absolute')
        more.locator('summary').press('Enter')
        expect(folder).to_be_hidden()
        for text in ('attic-pc', 'not/absolute'):
            expect(more.get_by_role('list')).to_contain_text(text)

        sp.save(page)
        expect(folder).to_be_focused(timeout=sp.SUBMIT_WAIT_MS)
        expect(more.locator('.setup-error')).to_have_count(1)
        expect(page.get_by_role('alert')).to_contain_text('Some fields need a change')
        assert fake.applied() == []
        sp.fill_data_folder(page, data_root)
        sp.save(page)
        expect(page.get_by_text('Sethlans is restarting')).to_be_visible(timeout=sp.SUBMIT_WAIT_MS)
        assert _saved_mode(proc) == 'manager_worker'
        [payload] = fake.applied()
        assert payload == {'compute': 'cpu', 'cards': [], 'combine': False,
                           'unreal_enabled': False, 'ui_password': sp.WORKER_PASSWORD, 'name': 'attic-pc'}


def test_saved_card_not_on_this_machine_must_be_turned_off(browser, tmp_path, data_root):  # noqa: F811
    """FR-WZ-4 (worker-card-selection O10; frontend review B1): a saved card this machine no
    longer has stays on as "not found on this computer", setup does not go on while it is on,
    and once it is off the submit goes through with the remaining card."""
    with sp.setup_server(tmp_path, ((0, sp.ENROLLED),), sp.SAVED_GONE_CARD) as (proc, fake), \
            sp.phone_page(browser) as page:
        sp.open_form(page, proc)
        sp.choose(page, 'Only render')
        sp.next_step(page, 'Which manager does it work for?')
        sp.choose(page, sp.FARM['name'])
        page.get_by_label('Enrollment key').fill(KEY_ACCEPTED)
        sp.next_step(page, 'What may Sethlans render with?')
        gone = _switch(page, 'not found on this computer')
        expect(gone).to_be_checked()
        expect(page.locator('.missing-card')).to_contain_text(sp.GONE_CARD)
        expect(_switch(page, sp.CARD_A['name'])).to_be_checked()
        page.get_by_role('button', name='Next:').click()
        expect(page.get_by_text('Turn off the card that was not found.')).to_be_visible()

        gone.click()
        expect(gone).to_have_count(0)
        sp.next_step(page, "A password for this computer's page")
        sp.fill_page_password(page)
        sp.last_step_with_folder(page, data_root)
        sp.save(page)
        expect(page.locator('app-setup-finish')).to_contain_text('You can close this tab',
                                                                 timeout=sp.SUBMIT_WAIT_MS)
        [payload] = fake.applied()
        assert payload['cards'] == [sp.CARD_A['address']]


def test_back_and_reload_lose_nothing_but_passwords(browser, reader):
    """#882: Back goes one step back and asks before it leaves the setup; a reload asks for the
    token and comes back to the step with the entries, without the passwords."""
    with sp.phone_page(browser) as page:
        page.goto('about:blank')
        sp.open_form(page, reader)
        sp.next_step(page, 'What may Sethlans render with?')
        _switch(page, sp.CARD_B['name']).click()
        sp.next_step(page, 'Your account')
        sp.fill_admin(page)

        page.reload()
        sp.enter_token(page, reader.token)
        expect(sp.heading(page, 'Your account')).to_be_visible(timeout=sp.FORM_WAIT_MS)
        expect(page.get_by_text('Only passwords and keys have to be entered again.')).to_be_visible()
        expect(page.get_by_label('Username')).to_have_value('farmadmin')
        expect(page.get_by_label('Password', exact=True)).to_have_value('')

        page.go_back()
        expect(_switch(page, sp.CARD_B['name'])).to_be_checked()
        page.go_back()
        expect(sp.heading(page, sp.FIRST_STEP)).to_be_visible()
        page.go_back()
        page.get_by_role('dialog', name='Leave the setup?').get_by_role('button', name='Cancel').click()
        expect(page).to_have_url(re.compile(r'/setup/\?step=computer$'))
        page.go_back()
        page.get_by_role('dialog', name='Leave the setup?').get_by_role('button', name='Leave').click()
        expect(page).to_have_url('about:blank')


def test_steps_fit_phone_width(browser, reader):
    """FR-WZ-10, #936 (phone width): the page scrolls only vertically at 390 px, in every step (the
    card list, the discovered managers with their long ids) and with "More settings" open."""
    with sp.phone_page(browser) as page:
        def fits():
            return page.evaluate('() => document.documentElement.scrollWidth <= document.documentElement.clientWidth')

        sp.open_form(page, reader)
        sp.choose(page, 'Only render')
        assert fits()
        sp.next_step(page, 'Which manager does it work for?')
        assert fits()
        page.get_by_role('button', name='Back', exact=True).click()
        sp.choose(page, 'Manage and render')
        sp.next_step(page, 'What may Sethlans render with?')
        assert fits()
        sp.next_step(page, 'Your account')
        sp.fill_admin(page)
        assert fits()
        sp.last_step(page)
        assert fits()
        sp.toggle_more_settings(page)
        expect(page.get_by_label('Data folder')).to_be_visible()
        assert fits()

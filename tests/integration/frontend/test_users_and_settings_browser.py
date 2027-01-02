# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Users, Settings and Blender versions pages in a real browser against the real manager (#883): what each
action does to the database, what the pages say when it is refused, the keyboard, and a phone.
"""
import pytest
from django.contrib.auth.models import User
from playwright.sync_api import expect

from workers.models import (
    Account, AccountApproval, ManagerSettings, Project, QueueSetting, SecondStep, SupportedBlenderVersion,
)

from tests.integration.manager.accounts.second_step_helpers import turn_on

from . import _manager_worker_list_browser as lb

pytestmark = lb.needs_built_frontend

PHONE = {'width': 390, 'height': 844}


@pytest.fixture(scope='module')
def chromium():
    """This module's own Chromium (issue #277)."""
    with lb.own_chromium() as browser:
        yield browser


@pytest.fixture
def ui_page(chromium):
    context = chromium.new_context(viewport={'width': 1280, 'height': 800})
    yield context.new_page()
    context.close()


@pytest.fixture
def manager(monkeypatch, transactional_db, settings, tmp_path):
    monkeypatch.setenv('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')
    with lb.served_manager(settings, tmp_path) as base_url:
        yield base_url


def _person(name, approval=AccountApproval.APPROVED, **fields):
    user = User.objects.create_user(username=name, password='a-good-pass-1', is_active=approval == AccountApproval.APPROVED)
    Account.objects.filter(user=user).delete()
    Account.objects.create(user=user, username_key=name, approval=approval, **fields)
    return user


def _version(series, default=False):
    major, minor = series.split('.')
    # The first test of a run still has the version a new manager starts with.
    return SupportedBlenderVersion.objects.update_or_create(series=series, defaults={
        'major': int(major), 'minor': int(minor), 'resolved_version': f'{series}.3', 'is_default': default})[0]


def _open(page, base_url, path, wait):
    lb.log_in(page, base_url)
    page.goto(f'{base_url}{path}')
    page.wait_for_selector(wait)


def _settings():
    return ManagerSettings.objects.get(pk=1)


def _no_sideways_scrolling(page):
    return page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')


def _setting(page, name):
    return page.get_by_role('switch', name=name)


def test_a_sign_up_is_accepted_or_refused_by_keyboard(manager, ui_page):
    _person('chris', AccountApproval.PENDING)
    _person('dana', AccountApproval.PENDING)
    _open(ui_page, manager, '/users', 'app-sign-up-box')
    expect(ui_page.locator('.page-head .sentence')).to_have_text('1 person, 2 waiting.')

    ui_page.get_by_role('button', name='Accept chris').press('Enter')
    expect(ui_page.locator('tr[data-name=chris] .state')).to_have_text('Active')
    expect(ui_page.locator('h1')).to_be_focused()  # the box with the button is gone
    assert User.objects.get(username='chris').is_active

    ui_page.get_by_role('button', name='Refuse dana').click()
    ui_page.get_by_role('dialog').get_by_role('button', name='Refuse').click()
    expect(ui_page.locator('.page-head .sentence')).to_have_text('2 people.')
    assert not User.objects.filter(username='dana').exists()


def test_the_menu_of_an_account_changes_it(manager, ui_page):
    ana = _person('ana')
    Project.objects.create(name='Short', blender_version=_version('4.5', default=True), owner=ana)
    _open(ui_page, manager, '/users', 'tr[data-name=ana]')
    row = ui_page.locator('tr[data-name=ana]')

    lb.choose(ui_page, 'ana', 'Let use Unreal')
    expect(row.locator('.unreal-cell')).to_contain_text('yes')
    assert Account.objects.get(user=ana).may_send_unreal

    lb.choose(ui_page, 'ana', 'Switch off account')
    ui_page.get_by_role('dialog').get_by_role('button', name='Switch off').click()
    expect(row.locator('.state')).to_have_text('Switched off')
    expect(ui_page.get_by_role('button', name='More for ana')).to_be_focused()
    assert not User.objects.get(pk=ana.pk).is_active

    lb.choose(ui_page, 'ana', 'Delete')
    expect(ui_page.get_by_role('dialog')).to_contain_text('1 project moves to you.')
    ui_page.get_by_role('dialog').get_by_role('button', name='Delete').click()
    expect(row).to_have_count(0)
    assert Project.objects.get(name='Short').owner.username == lb.ADMIN_NAME


def test_the_phone_code_of_somebody_who_lost_the_phone_is_turned_off(manager, ui_page):
    ana = _person('ana')
    turn_on(ana)
    _open(ui_page, manager, '/users', 'tr[data-name=ana]')
    cell = ui_page.locator('tr[data-name=ana] .phone-code-cell')
    expect(cell).to_have_text('on', use_inner_text=True)

    lb.choose(ui_page, 'ana', 'Turn off phone code')
    ui_page.get_by_role('dialog').get_by_role('button', name='Turn off').click()
    expect(cell).to_have_text('off', use_inner_text=True)
    assert not SecondStep.objects.filter(user=ana).exists()
    ui_page.get_by_role('button', name='More for ana').click()
    expect(ui_page.get_by_role('menuitem', name='Reset password')).to_be_visible()
    expect(ui_page.get_by_role('menuitem', name='Turn off phone code')).to_have_count(0)


def test_an_account_that_went_meanwhile_is_said_and_leaves_the_list(manager, ui_page):
    ana = _person('ana')
    _open(ui_page, manager, '/users', 'tr[data-name=ana]')
    Account.objects.filter(user=ana).delete()
    ana.delete()
    lb.choose(ui_page, 'ana', 'Let use Unreal')
    expect(ui_page.locator('tr[data-name=ana]')).to_have_count(0)
    expect(ui_page.locator('mat-snack-bar-container')).to_be_visible()


def test_a_person_added_here_must_change_the_password(manager, ui_page):
    _open(ui_page, manager, '/users', 'app-user-table')
    ui_page.get_by_role('button', name='Add a person').click()
    dialog = ui_page.get_by_role('dialog')
    expect(dialog).to_contain_text('They must change it at their first sign-in.')
    dialog.get_by_label('Username').fill('fresh')
    dialog.get_by_label('Password').fill('a-good-pass-1')
    dialog.get_by_role('button', name='Add').click()
    expect(ui_page.locator('tr[data-name=fresh]')).to_be_visible()
    assert Account.objects.get(user__username='fresh').must_change_password


def test_a_switch_keeps_what_another_admin_set_meanwhile(manager, ui_page):
    _open(ui_page, manager, '/settings', 'app-account-settings mat-slide-toggle')
    ManagerSettings.objects.filter(pk=1).update(user_scene_limit_gb=50)
    _setting(ui_page, 'People can sign up').click()
    expect(ui_page.locator('app-setting-row', has_text='People can sign up').locator('.saved')).to_have_text('Saved')
    assert (_settings().signup_enabled, _settings().user_scene_limit_gb) == (True, 50)
    expect(ui_page.get_by_role('textbox', name='Scene space for each person')).to_have_value('50')


def test_letting_people_in_without_an_admin_asks_first(manager, ui_page):
    _open(ui_page, manager, '/settings', 'app-account-settings mat-slide-toggle')
    approval = _setting(ui_page, 'An admin accepts new accounts')
    approval.click()
    expect(ui_page.get_by_role('dialog')).to_contain_text('checked, not sandboxed')
    ui_page.get_by_role('dialog').get_by_role('button', name='Cancel').click()
    expect(approval).to_be_checked()
    assert _settings().signup_needs_approval

    approval.click()
    ui_page.get_by_role('dialog').get_by_role('button', name='Let them in').click()
    expect(ui_page.locator('.approval-warning')).to_be_visible()
    assert not _settings().signup_needs_approval


def test_the_queue_switch_pauses_the_farm_and_goes_back_when_it_fails(manager, ui_page):
    _open(ui_page, manager, '/settings', '.queue-switch')
    work = _setting(ui_page, 'Take new work')
    work.click()
    expect(ui_page.locator('.paused')).to_be_visible()
    assert QueueSetting.get_instance().queue_paused

    ui_page.route('**/api/queue-settings/resume/', lambda route: route.abort())
    work.click()
    expect(ui_page.locator('app-queue-setting .problem')).to_contain_text('could not be saved')
    expect(work).not_to_be_checked()


def test_a_typed_setting_is_saved_by_its_own_button(manager, ui_page):
    _open(ui_page, manager, '/settings', 'app-share-setting input')
    space = ui_page.get_by_role('textbox', name='Scene space for each person')
    expect(ui_page.get_by_role('button', name='Save')).to_have_count(0)
    space.fill('0')
    expect(ui_page.locator('.wrong').first).to_contain_text('from 1')
    space.fill('20')
    ui_page.get_by_role('button', name='Save').click()
    expect(ui_page.get_by_role('button', name='Save')).to_have_count(0)
    expect(space).to_be_focused()
    assert _settings().user_scene_limit_gb == 20

    folder = ui_page.get_by_role('textbox', name='Shared folder')
    folder.fill('nas/projects')
    folder.press('Enter')
    expect(ui_page.locator('app-share-setting .problem')).to_contain_text('Shared folder:')
    folder.fill('\\\\NAS.example.lan\\projects')
    folder.press('Enter')
    expect(folder).to_have_value('\\\\nas.example.lan\\projects')
    assert _settings().sethlans_share == '\\\\nas.example.lan\\projects'


def test_blender_versions_change_the_default_and_go_with_their_projects(manager, ui_page):
    old, new = _version('4.5', default=True), _version('5.2')
    Project.objects.create(name='Short', blender_version=old)
    _open(ui_page, manager, '/settings/blender', '.version')
    marked = ui_page.locator('nav [aria-current=page]')
    expect(marked).to_have_count(1)
    expect(marked).to_have_text('Blender versions')

    ui_page.get_by_role('button', name='Make Blender 5.2 the default').click()
    expect(ui_page.locator('.version', has_text='Blender 5.2').locator('.default')).to_be_visible()
    ui_page.get_by_role('button', name='Remove Blender 4.5').click()
    expect(ui_page.get_by_role('dialog')).to_contain_text('1 project moves to Blender 5.2 (5.2.3).')
    ui_page.get_by_role('dialog').get_by_role('button', name='Remove').click()
    expect(ui_page.locator('.version')).to_have_count(1)
    expect(ui_page.get_by_role('button', name='Remove Blender')).to_have_count(0)  # the only one stays
    assert Project.objects.get(name='Short').blender_version == new


@pytest.mark.parametrize('path, wait', [
    ('/users', 'tr[data-name=somebody-with-a-very-long-name-1]'), ('/settings', 'app-share-setting input'),
    ('/settings/blender', '.version'), ('/admin/system-status', '.part-card, .empty-card, .error-card'),
    ('/account', 'app-password-form'), ('/plugins', '.plugin'),
])
def test_the_pages_fit_a_phone(manager, ui_page, path, wait):
    _person('somebody-with-a-very-long-name-1')
    _person('chris', AccountApproval.PENDING)
    _version('4.5', default=True)
    _version('5.2')
    ui_page.set_viewport_size(PHONE)
    _open(ui_page, manager, path, wait)
    assert _no_sideways_scrolling(ui_page)

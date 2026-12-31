# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The History page in a real browser against the real manager (#885)."""
from datetime import timedelta

import pytest
from django.contrib.auth.models import User
from django.utils import timezone
from playwright.sync_api import expect

from workers.models import Project, RenderRecord, SupportedBlenderVersion, Worker

from . import _manager_worker_list_browser as lb

pytestmark = lb.needs_built_frontend
HOSTILE = '<img src=x onerror="window.__xss=1">'
LOOK_MS = 30_000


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


@pytest.fixture
def project(transactional_db):
    version, _ = SupportedBlenderVersion.objects.get_or_create(
        series='4.5', defaults={'major': 4, 'minor': 5, 'resolved_version': '4.5.3', 'is_default': True})
    return Project.objects.create(name='Lighthouse', blender_version=version)


def _record(project, frame, minutes=1, **fields):
    """A try of a frame that ended ``minutes`` ago."""
    ended = timezone.now() - timedelta(minutes=minutes)
    return RenderRecord.objects.create(**{
        'project': project, 'project_name': project.name, 'job_id': 10 ** 6 + frame, 'claim_generation': 1,
        'render_name': 'Walk', 'piece_kind': 'frame', 'frame': frame, 'renderer': 'BLENDER', 'render_engine': 'CYCLES',
        'worker_name': 'Workstation 1', 'started_at': ended - timedelta(seconds=80), 'ended_at': ended, 'result': 'done',
        'device': {'kind': 'gpu', 'cards': [{'key': 'pci:0000:01:00.0', 'card_kind': None, 'name': 'Radeon RX 7900 XT'}]},
        **fields})


def _open(page, manager, query=''):
    lb.log_in(page, manager)
    page.goto(f'{manager}/history{query}')


def _tries(page):
    return page.locator('app-history-table .what .more')


def test_the_choices_stand_in_the_address_and_survive_reload_and_back(manager, project, ui_page):
    """#885: each choice reaches the server, a reload and a way back from the project keep it."""
    worker = Worker.objects.create(hostname='box', name='Render box', approval='accepted')
    _record(project, 1)
    _record(project, 2, 2, result='failed', worker=worker, worker_name=worker.name)
    _record(project, 3, 60 * 24 * 20, result='failed', worker=worker, worker_name=worker.name)
    errors = lb.watch_page(ui_page)
    lb.log_in(ui_page, manager)
    ui_page.get_by_role('link', name='History').click()
    expect(_tries(ui_page)).to_have_text(['Walk, Frame 1', 'Walk, Frame 2'])
    expect(ui_page.locator('.sentence')).to_have_text('Kept for 90 days.')
    ui_page.get_by_role('combobox', name='Machine').select_option('Render box')
    expect(_tries(ui_page)).to_have_text(['Walk, Frame 2'])
    ui_page.get_by_role('combobox', name='Result').select_option('Failed')
    ui_page.get_by_role('combobox', name='Period').select_option('Last 30 days')
    expect(_tries(ui_page)).to_have_text(['Walk, Frame 2', 'Walk, Frame 3'])
    ui_page.reload()
    expect(_tries(ui_page)).to_have_text(['Walk, Frame 2', 'Walk, Frame 3'])
    expect(ui_page.get_by_role('combobox', name='Machine').locator('option:checked')).to_have_text('Render box')
    ui_page.get_by_role('link', name='Lighthouse').first.press('Enter')
    expect(ui_page.get_by_role('heading', name='Lighthouse')).to_be_visible()
    ui_page.go_back()
    expect(_tries(ui_page)).to_have_text(['Walk, Frame 2', 'Walk, Frame 3'])
    ui_page.go_back()
    ui_page.get_by_role('searchbox', name='Search').fill('light')
    ui_page.wait_for_url('**search=light**')
    assert errors == []


def test_more_is_shown_by_keyboard_and_a_new_render_moves_nothing(manager, project, ui_page):
    """#885: a render that ends meanwhile neither moves the list nor doubles a line; more is read on from its first line."""
    for frame in range(1, 121):
        _record(project, frame, frame)
    ui_page.set_viewport_size({'width': 360, 'height': 800})
    ui_page.clock.install()
    _open(ui_page, manager)
    expect(_tries(ui_page)).to_have_count(50)
    first = ui_page.locator('.try').first
    top = first.bounding_box()['y']
    _record(project, 999, 0)
    ui_page.clock.fast_forward(LOOK_MS)
    show = ui_page.get_by_role('button', name='Show new renders')
    expect(show).to_be_visible()
    assert first.bounding_box()['y'] == top

    more = ui_page.get_by_role('button', name='Show more')
    ui_page.route('**/api/render-history/?**cursor=**', lambda route: route.abort())
    more.press('Enter')
    expect(ui_page.get_by_text('More could not be read.')).to_be_in_viewport()
    expect(more).to_be_focused()
    ui_page.unroute('**/api/render-history/?**cursor=**')
    more.press('Enter')
    expect(_tries(ui_page)).to_have_text([f'Walk, Frame {frame}' for frame in range(1, 101)])
    expect(ui_page.locator('.try .what').nth(50)).to_be_focused()
    expect(more).to_be_visible()  # there is still more

    ui_page.route('**/api/render-history/**', lambda route: route.abort())
    show.press('Enter')
    expect(ui_page.get_by_role('button', name='Try again')).to_be_visible()
    expect(ui_page.get_by_role('heading', name='History')).to_be_focused()
    ui_page.unroute('**/api/render-history/**')
    ui_page.get_by_role('button', name='Try again').press('Enter')
    expect(_tries(ui_page).first).to_have_text('Walk, Frame 999')
    expect(ui_page.get_by_role('heading', name='History')).to_be_focused()


def test_a_page_left_open_over_midnight_and_projects_of_one_name(manager, project, ui_page):
    """#885: "today" becomes "yesterday" without a reload; the owner tells two projects of one name apart."""
    _record(project, 1, 0)
    for name in ('ana', 'ben'):
        Project.objects.create(name='Harbour', blender_version=project.blender_version,
                               owner=User.objects.create_user(name, password='a-pw-3f9b2c'))
    ui_page.clock.install()
    _open(ui_page, manager)
    expect(ui_page.locator('.ended')).to_contain_text('today')
    expect(ui_page.get_by_role('combobox', name='Project').locator('option')).to_have_text(
        ['All projects', 'Harbour (ana)', 'Harbour (ben)', 'Lighthouse'])
    ui_page.clock.fast_forward(24 * 60 * 60 * 1000)
    expect(ui_page.locator('.ended')).to_contain_text('yesterday')


def test_a_refused_answer_keeps_the_list(manager, project, ui_page):
    """#885: the page says so and reads it again when asked."""
    _record(project, 1)
    _record(project, 2, 2, result='canceled')
    _open(ui_page, manager)
    expect(_tries(ui_page)).to_have_count(2)
    ui_page.route('**/api/render-history/**', lambda route: route.abort())
    ui_page.get_by_role('combobox', name='Result').select_option('Canceled')
    expect(ui_page.get_by_role('alert')).to_contain_text('The history could not be read.')
    expect(_tries(ui_page)).to_have_count(2)
    ui_page.unroute('**/api/render-history/**')
    ui_page.get_by_role('button', name='Try again').click()
    expect(_tries(ui_page)).to_have_text(['Walk, Frame 2'])


def test_a_phone_and_a_deleted_project_with_a_hostile_name(manager, project, ui_page):
    """#885: at 360 px nothing leaves the page; the name of a deleted project is plain text."""
    _record(project, 1, project_name=HOSTILE, worker_name='W' * 63, render_name='long-name-without-a-space-' * 6)
    project.delete()
    ui_page.set_viewport_size({'width': 360, 'height': 800})
    _open(ui_page, manager)
    expect(ui_page.locator('.try .project')).to_have_text(HOSTILE)
    expect(ui_page.locator('.try a')).to_have_count(0)
    assert ui_page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert ui_page.evaluate('window.__xss') is None


def test_the_page_is_for_admins(manager, project, ui_page):
    """#885: a person has no entry in the menu, and the address leads elsewhere."""
    _record(project, 1)
    User.objects.create_user('ana', password='ana-pw-3f9b2c')
    ui_page.goto(f'{manager}/login')
    ui_page.locator('input[formcontrolname=username]').fill('ana')
    ui_page.locator('input[formcontrolname=password]').fill('ana-pw-3f9b2c')
    ui_page.locator('button[type=submit]').click()
    ui_page.wait_for_url(f'{manager}/')
    expect(ui_page.get_by_role('link', name='History')).to_have_count(0)
    ui_page.goto(f'{manager}/history')
    ui_page.wait_for_url(f'{manager}/')

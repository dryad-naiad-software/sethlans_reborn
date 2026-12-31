# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The page of a project in a real browser against the real manager (#869): a render from the list on top and Back,
a refresh that disturbs nobody, an action and its refusal by the server, single frames, and what a person sees.
"""
import pytest
from django.contrib.auth import get_user_model
from playwright.sync_api import expect

from workers.models import Animation, Asset, Job, JobStatus, Project, SupportedBlenderVersion, Worker

from tests.integration.manager import estimate_helpers as estimates

from . import _manager_worker_list_browser as lb

pytestmark = lb.needs_built_frontend
HOSTILE = '<img src=x onerror="window.__xss=1">'
PERSON_PASSWORD = 'ana-pw-3f9b2c'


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
def asset(transactional_db):
    version, _ = SupportedBlenderVersion.objects.get_or_create(
        series='4.5', defaults={'major': 4, 'minor': 5, 'resolved_version': '4.5.3', 'is_default': True})
    project = Project.objects.create(name='Lighthouse', blender_version=version)
    return estimates.plain_asset(project, 'lighthouse.blend')


def _animation(asset, name, *states, status):
    row = estimates.animation(asset, *[{'status': state} for state in states], name=name)
    Animation.objects.filter(pk=row.pk).update(status=status)
    return row


def _open(page, manager, asset, query=''):
    lb.log_in(page, manager)
    page.goto(f'{manager}/projects/{asset.project_id}{query}')


def _top(page):
    return page.locator('app-top-render').get_by_role('heading', level=2)


def test_a_render_of_the_list_goes_to_the_top_and_back_returns(manager, asset, ui_page):
    """#869: the address holds the choice, the focus follows it, and a new visit opens the same render."""
    _animation(asset, 'Draft', JobStatus.DONE, JobStatus.DONE, status=JobStatus.DONE)
    _animation(asset, 'Final', JobStatus.DONE, JobStatus.RENDERING, status=JobStatus.RENDERING)
    _open(ui_page, manager, asset)
    expect(_top(ui_page)).to_have_text('Final')

    ui_page.get_by_role('link', name='Draft').press('Enter')
    expect(_top(ui_page)).to_have_text('Draft')
    expect(_top(ui_page)).to_be_focused()
    ui_page.reload()
    expect(_top(ui_page)).to_have_text('Draft')
    expect(ui_page.locator('app-render-row .name')).to_have_text(['Final'])
    ui_page.go_back()
    expect(_top(ui_page)).to_have_text('Final')


def test_a_refresh_leaves_the_menu_and_the_open_list_alone(manager, asset, ui_page):
    """#869: a frame is finished meanwhile; the count follows, the open menu and its focus stay."""
    row = _animation(asset, 'Final', JobStatus.DONE, JobStatus.RENDERING, JobStatus.QUEUED, status=JobStatus.RENDERING)
    _open(ui_page, manager, asset)
    ui_page.get_by_role('button', name='Show every frame').click()
    expect(ui_page.locator('app-render-parts tbody tr')).to_have_count(3)
    ui_page.get_by_role('button', name='More for Final').press('Enter')
    focused = ui_page.locator('.mat-mdc-menu-item:focus')
    first = focused.inner_text()

    Job.objects.filter(animation=row, status=JobStatus.RENDERING).update(status=JobStatus.DONE)
    expect(ui_page.locator('app-render-facts dl')).to_contain_text('2 of 3', timeout=lb.POLL_WAIT_MS)
    expect(focused).to_have_text(first)
    expect(ui_page.locator('app-render-parts .part-state')).to_have_text(['Done', 'Done', 'Waiting'])


def test_a_pause_reaches_the_server_and_a_refusal_shows_its_own_words(manager, asset, ui_page):
    """#869: Pause turns into Resume in the same place. A video being built blocks a delete with a reason."""
    row = _animation(asset, 'Final', JobStatus.DONE, JobStatus.QUEUED, status=JobStatus.RENDERING)
    _open(ui_page, manager, asset)
    ui_page.get_by_role('button', name='Pause', exact=True).click()
    expect(ui_page.get_by_role('button', name='Resume', exact=True)).to_be_focused()
    assert Job.objects.get(animation=row, status=JobStatus.QUEUED).is_paused

    row.videos.create(settings={'preset': 'web_h264'}, status='ASSEMBLING')
    ui_page.get_by_role('button', name='More for Final').click()
    ui_page.get_by_role('menuitem', name='Delete').click()
    with ui_page.expect_response(lambda r: r.request.method == 'DELETE') as answer:
        ui_page.locator('mat-dialog-container').get_by_role('button', name='Delete').click()
    assert answer.value.status == 409
    expect(ui_page.locator('mat-snack-bar-container').last).to_contain_text(answer.value.json()['error'])
    expect(_top(ui_page)).to_have_text('Final')


def test_a_failed_frame_says_why_and_is_tried_again(manager, asset, ui_page):
    """#869: the text of a machine is text; "Try again" queues that frame only."""
    row = _animation(asset, 'Final', JobStatus.DONE, JobStatus.ERROR, JobStatus.ERROR, status=JobStatus.ERROR)
    Job.objects.filter(animation=row, status=JobStatus.ERROR).update(error_message=HOSTILE)
    Animation.objects.filter(pk=row.pk).update(error_message=HOSTILE)
    _open(ui_page, manager, asset)
    expect(ui_page.locator('app-render-facts .reason')).to_contain_text(HOSTILE)
    ui_page.get_by_role('button', name='Show every frame').click()
    ui_page.get_by_role('checkbox', name='Only failed').check()
    expect(ui_page.locator('app-render-parts tbody tr')).to_have_count(2)
    expect(ui_page.locator('app-render-parts tbody tr').first).to_contain_text(HOSTILE)

    ui_page.locator('app-render-parts .again').first.click()
    expect(ui_page.locator('app-render-parts tbody tr')).to_have_count(1)
    assert Job.objects.filter(animation=row, status=JobStatus.QUEUED).count() == 1
    assert ui_page.evaluate('window.__xss') is None


def test_a_person_sees_their_project_without_machines_and_nobody_elses(manager, asset, ui_page):
    """#869: no machine is named to a person, and a project of somebody else is not found."""
    person = get_user_model().objects.create_user('ana', password=PERSON_PASSWORD)
    row = _animation(asset, 'Final', JobStatus.DONE, JobStatus.RENDERING, status=JobStatus.RENDERING)
    worker = Worker.objects.create(hostname='ws-secret', name='Workstation Secret')
    Job.objects.filter(animation=row).update(assigned_worker=worker)
    Project.objects.filter(pk=asset.project_id).update(owner=person)
    other = Project.objects.create(name='Not hers', blender_version=asset.project.blender_version)
    Asset.objects.create(name='other', project=other)
    ui_page.goto(f'{manager}/login')
    ui_page.locator('input[formcontrolname=username]').fill('ana')
    ui_page.locator('input[formcontrolname=password]').fill(PERSON_PASSWORD)
    ui_page.locator('button[type=submit]').click()
    ui_page.wait_for_url(lambda url: '/login' not in url)
    ui_page.goto(f'{manager}/projects/{asset.project_id}')
    expect(_top(ui_page)).to_have_text('Final')
    ui_page.get_by_role('button', name='Show every frame').click()
    expect(ui_page.locator('app-render-parts tbody tr')).to_have_count(2)
    expect(ui_page.locator('main, mat-sidenav-content').first).not_to_contain_text('ecret')
    expect(ui_page.locator('app-render-facts dl')).not_to_contain_text('Machines')
    ui_page.goto(f'{manager}/projects/{other.pk}')
    expect(ui_page.get_by_role('heading', name='Project not found')).to_be_visible()

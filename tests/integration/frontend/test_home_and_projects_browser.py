# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Home and Projects pages in a real browser against the real manager (#863): the server's search and
filter with Back, a refresh that disturbs nobody, the card menu by keyboard, and what a machine renders.
"""
from datetime import timedelta

import pytest
from django.utils import timezone
from playwright.sync_api import expect

from workers.models import Animation, Asset, Job, JobStatus, Project, SupportedBlenderVersion, Worker

from tests.integration.manager import estimate_helpers as estimates

from . import _manager_worker_list_browser as lb

pytestmark = lb.needs_built_frontend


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


def _project(name, status, minutes_ago, worker=None):
    """A project whose animation of four frames has two done and two in ``status``, one rendering on ``worker``."""
    version, _ = SupportedBlenderVersion.objects.get_or_create(
        series='4.5', defaults={'major': 4, 'minor': 5, 'resolved_version': '4.5.3', 'is_default': True})
    asset = estimates.plain_asset(Project.objects.create(name=name, blender_version=version), f'{name} scene')
    at = timezone.now() - timedelta(minutes=minutes_ago)
    ended = at if status in (JobStatus.DONE, JobStatus.ERROR) else None
    pieces = [{'status': JobStatus.DONE}] * 2 + [{'status': status}] * 2
    row = estimates.animation(asset, *pieces, name='Final')
    Job.objects.filter(animation=row).update(submitted_at=at, completed_at=ended)
    Job.objects.filter(animation=row, status=JobStatus.RENDERING).update(assigned_worker=worker)
    Animation.objects.filter(pk=row.pk).update(status=status, submitted_at=at, completed_at=ended)
    Asset.objects.filter(pk=asset.pk).update(created_at=at)
    Project.objects.filter(pk=asset.project_id).update(created_at=at)
    return asset.project


def _names(page):
    return page.locator('app-project-card .name')


def test_search_and_state_are_kept_in_the_address_and_back_returns_to_them(manager, ui_page):
    """#863: the server searches and filters; from a project, Back shows the same choice again."""
    _project('Harbour day', JobStatus.ERROR, 1)
    _project('Harbour night', JobStatus.DONE, 2)
    _project('Kitchen', JobStatus.ERROR, 3)
    lb.log_in(ui_page, manager)
    ui_page.goto(f'{manager}/projects')
    expect(_names(ui_page)).to_have_text(['Harbour day', 'Harbour night', 'Kitchen'])

    ui_page.get_by_role('searchbox', name='Search projects').fill('harbour')
    expect(_names(ui_page)).to_have_text(['Harbour day', 'Harbour night'])
    ui_page.get_by_role('combobox', name='State').select_option('Failed')
    expect(_names(ui_page)).to_have_text(['Harbour day'])
    expect(ui_page.locator('app-project-card')).to_contain_text('2 frames failed')

    ui_page.locator('app-project-card app-project-picture').click(force=True)  # the link lies over the whole card
    expect(ui_page.get_by_role('heading', name='Harbour day')).to_be_visible()
    ui_page.go_back()
    expect(_names(ui_page)).to_have_text(['Harbour day'])
    expect(ui_page.get_by_role('searchbox')).to_have_value('harbour')
    ui_page.go_back()
    expect(_names(ui_page)).to_have_text(['Harbour day', 'Harbour night'])


def test_a_refresh_leaves_an_open_menu_and_the_order_alone(manager, ui_page):
    """#863: the poll brings a new state and another order of activity; the open menu and its focus stay.
    Then Delete by keyboard, after the question."""
    kitchen = _project('Kitchen', JobStatus.QUEUED, 1)
    bottles = _project('Bottles', JobStatus.DONE, 2)
    lb.log_in(ui_page, manager)
    ui_page.goto(f'{manager}/projects')
    more = ui_page.get_by_role('button', name='More for Bottles')
    more.press('Enter')
    pause = ui_page.get_by_role('menuitem', name='Pause')
    expect(pause).to_be_focused()

    Project.objects.filter(pk=kitchen.pk).update(is_paused=True)
    Job.objects.filter(asset__project=bottles).update(completed_at=timezone.now())
    expect(ui_page.locator('app-project-card').first).to_contain_text('project paused', timeout=lb.POLL_WAIT_MS)
    expect(_names(ui_page)).to_have_text(['Kitchen', 'Bottles'])
    expect(pause).to_be_focused()

    ui_page.keyboard.press('ArrowDown')
    ui_page.keyboard.press('Enter')
    dialog = ui_page.locator('mat-dialog-container')
    expect(dialog).to_contain_text('"Bottles"')
    dialog.get_by_role('button', name='Delete').press('Enter')
    expect(_names(ui_page)).to_have_text(['Kitchen'])
    expect(ui_page.get_by_role('heading', name='Projects')).to_be_focused()
    assert not Project.objects.filter(pk=bottles.pk).exists()


def test_home_shows_what_renders_where_and_what_needs_a_look(manager, ui_page):
    """#863: the machine names the project it renders; a failed project's button goes to it."""
    worker = lb.FakeWorker(manager, 'studio-pc')
    worker.beat(register=True)
    Worker.objects.filter(pk=worker.row.pk).update(status='RENDERING')  # as its next heartbeat would say
    _project('Lighthouse', JobStatus.RENDERING, 1, worker=worker.row)
    failed = _project('Harbour', JobStatus.ERROR, 5)
    _project('Kitchen', JobStatus.DONE, 9)
    lb.log_in(ui_page, manager)

    expect(ui_page.locator('.sentence')).to_have_text('1 project is rendering on 1 machine.')
    bar = ui_page.get_by_role('progressbar', name='Progress of Lighthouse')
    expect(bar).to_have_attribute('aria-valuenow', '50')
    expect(ui_page.locator('app-machines-panel li')).to_contain_text(['studio-pc'])
    expect(ui_page.locator('app-machines-panel li')).to_contain_text(['Lighthouse'])
    expect(ui_page.locator('app-just-finished li')).to_contain_text(['Kitchen'])
    ui_page.get_by_role('link', name='Look at Harbour').click()
    ui_page.wait_for_url(f'{manager}/projects/{failed.pk}')

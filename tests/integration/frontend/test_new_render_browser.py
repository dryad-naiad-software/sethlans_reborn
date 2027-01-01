# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
"New project" and "New render" in a real browser against the real manager (#871): both ways through the form,
the scene read by the real reader, Back and reload, the setting "Always start here", and what a person may do.
"""
import pytest
from django.contrib.auth import get_user_model
from playwright.sync_api import expect

from sethlans_manager import disk_reserve
from workers.models import Account, Animation, Asset, Job, Project, SupportedBlenderVersion

from tests.integration.manager.scene_helpers import SCENES

from . import _manager_worker_list_browser as lb

pytestmark = lb.needs_built_frontend
PERSON_PASSWORD = 'ana-pw-3f9b2c'
READ_WAIT_MS = 60_000  # the reader is a process of its own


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
    settings.SCENE_ROOT = tmp_path / 'scenes'
    settings.FILE_UPLOAD_TEMP_DIR = str(tmp_path / 'upload-tmp')
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    SupportedBlenderVersion.objects.all().delete()
    for series, default in (('4.5', False), ('5.0', True)):
        major, minor = series.split('.')
        SupportedBlenderVersion.objects.create(
            series=series, major=int(major), minor=int(minor), resolved_version=f'{series}.1', is_default=default)
    with lb.served_manager(settings, tmp_path) as base_url:
        yield base_url


def _choose(page, name='lighthouse_dusk.blend'):
    page.locator('input[type=file]').set_input_files(
        {'name': name, 'mimeType': 'application/octet-stream', 'buffer': (SCENES / 's45.blend').read_bytes()})


def _upload(page, name='lighthouse_dusk.blend'):
    _choose(page, name)
    # The project follows the Blender of the scene (4.5, not the default): the database is read after that answer.
    with page.expect_response(lambda answer: answer.request.method == 'PATCH', timeout=READ_WAIT_MS):
        page.get_by_role('button', name='Upload scene').click()
    expect(page.locator('.file-name')).to_contain_text(name)
    expect(page.locator('.scene-group')).to_be_focused()


def _button(page, name):
    return page.get_by_role('button', name=name, exact=True)


def _heading(page):
    return page.locator('.step-heading')


def test_a_scene_without_room_is_refused_before_it_is_sent(manager, ui_page, monkeypatch):
    """The page shows the manager's sentence; no project is made and no scene is sent. With room again it goes on."""
    lb.log_in(ui_page, manager)
    ui_page.goto(f'{manager}/projects/new')
    posts = []
    ui_page.on('request', lambda request: posts.append(request.url) if request.method == 'POST' else None)
    with monkeypatch.context() as full:
        full.setattr(disk_reserve, 'free_bytes', lambda _folder: 0)
        _choose(ui_page)
        ui_page.get_by_role('button', name='Upload scene').click()
        expect(ui_page.get_by_role('alert')).to_contain_text(disk_reserve.DISK_FULL_TEXT)
    assert posts == [] and not Project.objects.exists()
    _upload(ui_page)


def test_a_new_project_step_by_step_with_back_and_reload(manager, ui_page):
    """#871: file first, the values and the Blender of the scene, Back one step, a reload, the start."""
    lb.log_in(ui_page, manager)
    ui_page.goto(f'{manager}/projects')
    ui_page.locator('a.first-project').click()
    expect(ui_page).to_have_url(f'{manager}/projects/new')
    _upload(ui_page)
    project = Project.objects.get()
    assert project.name == 'lighthouse dusk'
    # The farm's default is 5.0; the scene was made with 4.5, which the farm has.
    expect(ui_page.locator('mat-select[formcontrolname=version]')).to_contain_text('4.5')
    project.refresh_from_db()
    assert project.blender_version.series == '4.5'
    expect(ui_page).to_have_url(f'{manager}/projects/new?project={project.pk}')

    _button(ui_page, 'Next: what to render').click()
    expect(_heading(ui_page)).to_be_focused()
    expect(ui_page.locator('input[formcontrolname=endFrame]')).to_have_value('48')
    ui_page.locator('input[formcontrolname=endFrame]').fill('10')
    _button(ui_page, 'Next: quality').click()
    expect(_heading(ui_page)).to_have_text('Quality')
    ui_page.go_back()
    expect(_heading(ui_page)).to_have_text('What to render')
    expect(ui_page.locator('input[formcontrolname=endFrame]')).to_have_value('10')

    ui_page.reload()
    expect(_heading(ui_page)).to_have_text('What to render')
    expect(ui_page.locator('input[formcontrolname=endFrame]')).to_have_value('10')
    _button(ui_page, 'Next: quality').click()
    _button(ui_page, 'Next: video').click()
    _button(ui_page, 'Next: check and start').click()
    ui_page.get_by_role('button', name='Start rendering 6 frames').click()
    expect(ui_page).to_have_url(f'{manager}/projects/{project.pk}')
    row = Animation.objects.get()
    assert (row.name, row.start_frame, row.end_frame, row.frame_step) == ('lighthouse dusk', 0, 10, 2)
    assert Asset.objects.get().scene_status == 'ready'
    # Size and samples "as in the scene": neither is sent.
    assert row.render_settings == {'render.image_settings.file_format': 'PNG'}

    # Back does not reopen the making of a project that has renders.
    writes = []
    ui_page.on('request', lambda request: writes.append(request.method) if request.method != 'GET' else None)
    ui_page.go_back()
    expect(ui_page).to_have_url(f'{manager}/projects/{project.pk}')
    assert writes == []


def test_advanced_on_one_page_and_render_again(manager, ui_page):
    """#871: every setting on one page, a taken name refused by the server, and a start from an old render."""
    lb.log_in(ui_page, manager)
    ui_page.goto(f'{manager}/projects/new')
    _button(ui_page, 'Advanced mode').click()
    expect(_button(ui_page, 'Guided')).to_be_visible()  # the file field of this way is there, not the one that goes
    _upload(ui_page)
    project = Project.objects.get()
    ui_page.locator('.group-machines').get_by_role('button', name='Change').click()
    ui_page.locator('mat-select[formcontrolname=renderDevice]').click()
    ui_page.get_by_role('option', name='CPU only').click()
    ui_page.get_by_role('button', name='Start rendering 25 frames').click()
    expect(ui_page).to_have_url(f'{manager}/projects/{project.pk}')
    assert Animation.objects.get().render_device == 'CPU'

    ui_page.get_by_role('button', name='New render', exact=True).click()
    expect(ui_page).to_have_url(f'{manager}/projects/{project.pk}/new-render?step=what')
    _button(ui_page, 'Advanced mode').click()
    expect(ui_page.locator('input[formcontrolname=name]')).to_have_value('lighthouse dusk 2')  # a free name
    ui_page.locator('input[formcontrolname=name]').fill('lighthouse dusk')
    ui_page.locator('button.start-render').click()
    expect(ui_page.locator('p.refusal')).to_contain_text('name')
    assert Animation.objects.count() == 1

    ui_page.goto(f'{manager}/projects/{project.pk}')
    ui_page.locator('app-top-render .more-button').click()
    ui_page.get_by_role('menuitem', name='Render again with changes').click()
    expect(ui_page).to_have_url(
        f'{manager}/projects/{project.pk}/new-render?from=animation-{Animation.objects.get().pk}&step=what')
    _button(ui_page, 'Advanced mode').click()
    ui_page.locator('.group-machines').get_by_role('button', name='Change').click()
    expect(ui_page.locator('mat-select[formcontrolname=renderDevice]')).to_contain_text('CPU only')


def test_always_start_here_is_stored_and_shown_on_the_account_page(manager, ui_page):
    """#871: the tick saves at once, the next visit opens that way, and the Account page shows and changes it."""
    lb.log_in(ui_page, manager)
    ui_page.goto(f'{manager}/projects/new')
    _button(ui_page, 'Advanced mode').click()
    expect(_button(ui_page, 'Guided')).to_be_visible()  # the tick has followed the way that is shown
    with ui_page.expect_response(lambda answer: 'new-project-mode' in answer.url):
        ui_page.get_by_role('checkbox', name='Always start here').check()
    expect(ui_page.get_by_role('checkbox', name='Always start here')).to_be_checked()
    ui_page.reload()
    expect(_button(ui_page, 'Guided')).to_be_visible()
    assert Account.objects.get(user__username=lb.ADMIN_NAME).new_project_mode == 'advanced'

    ui_page.goto(f'{manager}/account')
    expect(ui_page.get_by_role('radio', name='Advanced, everything on one page')).to_be_checked()
    with ui_page.expect_response(lambda answer: 'new-project-mode' in answer.url):
        ui_page.get_by_role('radio', name='Guided, step by step').check()
    ui_page.goto(f'{manager}/projects/new')
    expect(_button(ui_page, 'Advanced mode')).to_be_visible()


def test_a_person_on_a_phone_makes_a_picture_and_may_not_raise_the_priority(manager, ui_page):
    """#871: a person may follow the Blender of the scene; every step fits 390 px; priority Low or Normal."""
    get_user_model().objects.create_user('ana', password=PERSON_PASSWORD)
    ui_page.set_viewport_size({'width': 390, 'height': 800})
    ui_page.goto(f'{manager}/login')
    ui_page.locator('input[formcontrolname=username]').fill('ana')
    ui_page.locator('input[formcontrolname=password]').fill(PERSON_PASSWORD)
    ui_page.locator('button[type=submit]').click()
    ui_page.wait_for_url(lambda url: '/login' not in url)
    ui_page.goto(f'{manager}/projects/new')

    def fits():
        return ui_page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')

    _upload(ui_page, 'still.blend')
    project = Project.objects.get()
    expect(ui_page.locator('mat-select[formcontrolname=version]')).to_contain_text('4.5')
    assert fits()
    _button(ui_page, 'Next: what to render').click()
    tops = [ui_page.locator(f'input[formcontrolname={name}]').bounding_box()['y']
            for name in ('startFrame', 'endFrame', 'frameStep')]
    assert len(set(tops)) == 1, 'first, last and every stand side by side at 390 px'
    ui_page.get_by_text('One picture', exact=True).click()
    ui_page.locator('input[formcontrolname=frame]').fill('4')
    assert fits()
    _button(ui_page, 'Next: quality').click()
    expect(_heading(ui_page)).to_have_text('Quality')
    assert fits()
    _button(ui_page, 'Next: check and start').click()
    expect(ui_page.locator('.check-line')).to_have_count(5)
    assert fits()
    _button(ui_page, 'Advanced mode').click()
    ui_page.locator('.group-machines').get_by_role('button', name='Change').click()
    ui_page.locator('app-priority-select mat-select').click()
    expect(ui_page.get_by_role('option')).to_have_text(['Low', 'Normal'])
    ui_page.keyboard.press('Escape')
    assert fits()
    ui_page.locator('button.start-render').click()
    expect(ui_page).to_have_url(f'{manager}/projects/{project.pk}')
    job = Job.objects.get()
    assert (job.name, job.start_frame, job.priority) == ('still', 4, 1)
    project.refresh_from_db()
    assert project.blender_version.series == '4.5'

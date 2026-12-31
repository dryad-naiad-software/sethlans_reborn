# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The page of a project in a real browser against the real manager (#869): a render from the list on top and Back,
a refresh that disturbs nobody, an action and its refusal by the server, single frames, and what a person sees.
"""
import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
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
    ui_page.clock.install()
    _open(ui_page, manager, asset)
    ui_page.get_by_role('button', name='Show every frame').click()
    expect(ui_page.locator('app-render-parts tbody tr')).to_have_count(3)
    ui_page.get_by_role('button', name='More for Final').press('Enter')
    focused = ui_page.locator('.mat-mdc-menu-item:focus')
    first = focused.inner_text()

    Job.objects.filter(animation=row, status=JobStatus.RENDERING).update(status=JobStatus.DONE)
    lb.skip_to_next_poll(ui_page)
    expect(ui_page.locator('app-render-facts dl')).to_contain_text('2 of 3')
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
    expect(ui_page.locator('app-render-parts .again')).to_be_focused()
    assert Job.objects.filter(animation=row, status=JobStatus.QUEUED).count() == 1
    assert ui_page.evaluate('window.__xss') is None


def _claimed(jobs, worker, *names):
    cards = [{'key': f'pci:0000:0{number}:00.0', 'card_kind': None, 'name': name} for number, name in enumerate(names, 1)]
    jobs.update(
        assigned_worker=worker, started_at=timezone.now(), claim_device={'kind': 'gpu', 'cards': cards})


def test_an_admin_sees_the_card_beside_the_machine(manager, asset, ui_page):
    """#881, #889: in the list of frames; a long name keeps its room beside two buttons and pushes nothing out."""
    row = _animation(asset, 'Final', JobStatus.DONE, JobStatus.RENDERING, JobStatus.ERROR, status=JobStatus.RENDERING)
    worker = Worker.objects.create(hostname='ws1', name='Workstation-with-a-long-name-1')
    _claimed(row.jobs, worker, 'Radeon RX 7900 XT', 'Radeon RX 7900 XT')
    Job.objects.filter(animation=row, status=JobStatus.DONE).update(render_time_seconds=125)
    Job.objects.filter(animation=row, status=JobStatus.ERROR).update(last_output='Error: out of memory')
    ui_page.set_viewport_size({'width': 360, 'height': 800})
    _open(ui_page, manager, asset)
    ui_page.get_by_role('button', name='Show every frame').click()
    expect(ui_page.locator('app-render-parts .machine')).to_have_text([f'{worker.name}, 2 x Radeon RX 7900 XT'] * 3)
    failed = ui_page.locator('app-render-parts tbody tr').filter(has=ui_page.get_by_role('button', name='Show log'))
    expect(failed.get_by_role('button', name='Try again')).to_be_visible()
    assert failed.locator('.machine').bounding_box()['width'] > 100
    for width in (360, 700):
        ui_page.set_viewport_size({'width': width, 'height': 800})
        assert ui_page.locator('app-render-parts .table-scroll').evaluate('box => box.scrollWidth <= box.clientWidth'), width
        assert ui_page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width


def test_a_single_image_on_its_next_try_names_the_new_machine_and_card(manager, asset, ui_page):
    """#881: both tries only say "rendering"; a try that goes on does not ask for the job at every refresh."""
    job = Job.objects.create(asset=asset, name='Still', output_file_pattern='//s_####.png', status=JobStatus.RENDERING)
    jobs = Job.objects.filter(pk=job.pk)
    first, second = (Worker.objects.create(hostname=name, name=name) for name in ('Machine A', 'Machine B'))
    _claimed(jobs, first, 'Card A')
    asked = []
    ui_page.on('request', lambda request: request.url.endswith(f'/api/jobs/{job.pk}/') and asked.append(request.url))
    ui_page.clock.install()
    _open(ui_page, manager, asset)
    ui_page.get_by_role('button', name='Settings', exact=True).click()
    settings = ui_page.locator('app-render-settings')
    expect(settings).to_contain_text('Machine A, Card A')
    before = len(asked)
    for claim in (None, second):
        if claim:
            _claimed(jobs, claim, 'Card B')
        with ui_page.expect_response(lambda response: '/renders/?' in response.url):
            lb.skip_to_next_poll(ui_page)
    expect(settings).to_contain_text('Machine B, Card B')
    assert len(asked) == before + 1


def test_an_admin_reads_the_log_of_a_failed_frame(manager, asset, ui_page):
    """#889: opened at its end, as text and masked; Esc gives the focus back to the button."""
    row = _animation(asset, 'Final', JobStatus.DONE, JobStatus.ERROR, status=JobStatus.ERROR)
    text = 'Fra:2 Sample\n' * 300 + f'Error: /home/ann/a.blend {HOSTILE}\n'
    Job.objects.filter(animation=row, status=JobStatus.ERROR).update(last_output=text)
    _open(ui_page, manager, asset)
    ui_page.get_by_role('button', name='Show every frame').click()
    button = ui_page.get_by_role('button', name='Show log')
    expect(button).to_have_count(1)
    button.press('Enter')
    log = ui_page.get_by_role('region', name='Log')
    expect(log).to_contain_text(f'Error: /home/[redacted]/a.blend {HOSTILE}')
    assert log.evaluate('box => box.scrollTop > 0 && box.scrollTop + box.clientHeight >= box.scrollHeight - 1')
    with ui_page.expect_download() as download:
        ui_page.get_by_role('button', name='Download').click()
    saved = open(download.value.path(), encoding='utf-8').read()
    assert saved.startswith("Final, frame 1\nBlender's output") and 'redacted' in saved
    assert download.value.suggested_filename.endswith('-log.txt')
    ui_page.keyboard.press('Escape')
    expect(button).to_be_focused()
    assert ui_page.evaluate('window.__xss') is None


def test_delete_by_keyboard_returns_the_focus(manager, asset, ui_page):
    """#869: "No" gives the focus back to the "..." the question came from; after "Yes" it is on the heading."""
    _animation(asset, 'Draft', JobStatus.DONE, status=JobStatus.DONE)
    _animation(asset, 'Final', JobStatus.DONE, status=JobStatus.DONE)
    _open(ui_page, manager, asset)
    more = ui_page.get_by_role('button', name='More for Draft')
    dialog = ui_page.locator('mat-dialog-container')
    for answer in ('Cancel', 'Delete'):
        more.press('Enter')
        # Material moves the focus into the menu a moment after it opens, as a person would wait for.
        expect(ui_page.get_by_role('menuitem').first).to_be_focused()
        ui_page.keyboard.press('End')
        expect(ui_page.get_by_role('menuitem', name='Delete')).to_be_focused()
        ui_page.keyboard.press('Enter')
        dialog.get_by_role('button', name=answer).press('Enter')
        expect(dialog).to_have_count(0)
        if answer == 'Cancel':
            expect(more).to_be_focused()
    expect(more).to_have_count(0)
    expect(ui_page.get_by_role('heading', name='Lighthouse')).to_be_focused()


def test_the_page_comes_to_rest_when_the_render_of_the_address_is_gone(manager, asset, ui_page):
    """#869: among many renders it is looked for once, not again and again."""
    Job.objects.bulk_create(
        [Job(asset=asset, name=f'Test {number}', output_file_pattern='//f_####.png') for number in range(30)])
    asked = []
    ui_page.on('request', lambda request: '/renders/?' in request.url and asked.append(request.url.split('=')[-1]))
    _open(ui_page, manager, asset, '?render=animation-999')
    expect(ui_page.locator('.gone')).to_be_visible()
    ui_page.wait_for_timeout(1000)
    assert asked[:3] == ['26', '1000', '26'] and len(asked) <= 4


def test_a_person_sees_their_project_without_machines_and_nobody_elses(manager, asset, ui_page):
    """#869, #881: no machine or card is named to a person, and a project of somebody else is not found."""
    person = get_user_model().objects.create_user('ana', password=PERSON_PASSWORD)
    row = _animation(asset, 'Final', JobStatus.DONE, JobStatus.RENDERING, status=JobStatus.RENDERING)
    worker = Worker.objects.create(hostname='ws-secret', name='Workstation Secret')
    _claimed(row.jobs, worker, 'Secret card')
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

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Machines page in a real browser against the real manager (#878): what each card renders, a refresh that
disturbs nobody, and a phone.  Its actions are in ``test_worker_admin_actions_browser``.
"""
import pytest
from PIL import Image
from playwright.sync_api import expect

from workers.models import Project, SequenceShot, SupportedBlenderVersion, Worker

from tests.integration.manager import estimate_helpers as estimates
from tests.integration.manager.delete_lock_helpers import sequence_rows
from tests.integration.manager.unreal_helpers import BUILD, unreal_asset, unreal_project
from tests.unit.manager import card_report_helpers as literal

from . import _manager_worker_list_browser as lb

pytestmark = lb.needs_built_frontend

CARD, OTHER = 'GeForce RTX 5090', 'Radeon RX 7900 XT'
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


def _report(*cards, **fields):
    return literal.report(**{'cards': list(cards), 'alerts': [], 'notices': [], 'warnings': [], 'problem': '', **fields})


def _machine(base_url, hostname, *cards, **fields):
    worker = lb.FakeWorker(base_url, hostname)
    worker.beat(_report(*cards or (literal.card(name=CARD),), **fields), register=True)
    return worker


def _project(name):
    version, _ = SupportedBlenderVersion.objects.get_or_create(
        series='4.5', defaults={'major': 4, 'minor': 5, 'resolved_version': '4.5.3', 'is_default': True})
    return Project.objects.create(name=name, blender_version=version)


def _rendering(worker, project, thumbnail=None):
    """Frame 155 of an animation of ``project``, half done on ``worker``, after a finished frame with ``thumbnail``."""
    row = estimates.animation(estimates.plain_asset(_project(project)), estimates.done(100_000, thumbnail=thumbnail),
                              estimates.rendering(50_000, assigned_worker=worker.row, start_frame=155, end_frame=155))
    Worker.objects.filter(pk=worker.row.pk).update(status='RENDERING')
    return row.jobs.get(status='RENDERING')


def _rendering_shot(worker, project, shot):
    """A piece of an Unreal sequence of ``project`` that renders the shot named ``shot`` on ``worker``."""
    asset = unreal_asset(project=unreal_project(name=project))
    _discoveries, (submission,) = sequence_rows(asset, [1])
    SequenceShot.objects.create(submission=submission, index=1, name=shot, start_frame=0, end_frame=100)
    job, = estimates.add_pieces(asset, [estimates.rendering(
        60, assigned_worker=worker.row, renderer='UNREAL', engine_build=BUILD, unreal_kind='render',
        start_frame=0, end_frame=99)], sequence_submission=submission)
    return job


def test_the_cards_show_what_they_render_and_how_far(manager, ui_page, settings, tmp_path):
    """#878: the real answer of the manager: the job each card reports, by its id, with its project, piece, estimated
    progress and the picture of the frame finished before it; a card nobody ticked, and the headline."""
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    (tmp_path / 'media').mkdir()
    Image.new('RGB', (64, 36)).save(tmp_path / 'media' / 'frame_154.png')
    worker = _machine(manager, 'studio-pc')
    frame = _rendering(worker, 'Lighthouse at dusk', 'frame_154.png')
    shot = _rendering_shot(worker, 'Episode', 'Arrival_010')
    worker.store_card_status(literal.stored(
        cards=[literal.card(name=OTHER, job_id=shot.pk, renderer='UNREAL'),
               literal.card(key=literal.KEY_2, name=CARD, job_id=frame.pk, renderer='BLENDER'),
               literal.card(key='pci:0000:80:00.0', name='Third card', ticked=False, state='unticked')],
        alerts=[], notices=[], warnings=[]))
    errors = lb.watch_page(ui_page)
    lb.open_worker_list(ui_page, manager)

    expect(ui_page.locator('.sentence')).to_have_text('1 of 1 is online, 2 graphics cards are rendering.')
    machine = lb.worker_row(ui_page, 'studio-pc')
    expect(machine.locator('.state')).to_have_text('Rendering')
    rows = machine.locator('app-device-row')
    expect(rows.locator('.name')).to_have_text([OTHER, CARD, 'Third card'])
    expect(rows.locator('.text')).to_have_text(
        ['Episode, Arrival_010', 'Lighthouse at dusk, frame 155', 'not used by Sethlans'])
    expect(rows.nth(1).get_by_role('link')).to_have_attribute('href', f'/projects/{frame.asset.project_id}')
    bar = rows.nth(1).get_by_role('progressbar', name='Progress of Lighthouse at dusk, frame 155')
    expect(bar).to_have_attribute('aria-valuetext', 'estimated 50%')
    expect(machine.locator('img')).to_have_count(1)  # the shot has no finished picture yet
    picture = rows.nth(1).locator('img')
    expect(picture).to_have_attribute('src', f'{manager}/media/frame_154.png')
    expect(picture).to_have_js_property('naturalWidth', 64)  # loaded, not only linked
    assert errors == []


def test_a_refresh_disturbs_neither_open_details_nor_an_open_menu(manager, ui_page):
    """#878: another machine gets an alert, which belongs on top: not while somebody works on a machine."""
    _machine(manager, 'attic')
    studio = _machine(manager, 'studio')
    names = ui_page.locator('.machines h2')
    ui_page.clock.install()
    lb.open_worker_list(ui_page, manager)
    button = ui_page.get_by_role('button', name='Details of attic')
    button.press('Enter')
    change = lb.panel(ui_page, 'attic').get_by_role('button', name='Change')
    change.focus()

    studio.beat(_report(literal.card(name=CARD), alerts=[literal.alert(name=CARD)]))
    lb.wait_for_list_poll(ui_page)
    expect(lb.worker_row(ui_page, 'studio').locator('.note.alert')).to_be_visible()
    expect(names).to_have_text(['attic', 'studio'])
    expect(change).to_be_focused()
    expect(button).to_have_attribute('aria-expanded', 'true')

    more = ui_page.get_by_role('button', name='More for attic')
    more.press('Enter')
    first = ui_page.get_by_role('menuitem', name='Show its log')
    expect(first).to_be_focused()
    studio.beat(_report(literal.card(name=OTHER), alerts=[literal.alert(name=CARD)]))
    lb.wait_for_list_poll(ui_page)
    expect(lb.worker_row(ui_page, 'studio').locator('app-device-row .name')).to_have_text([OTHER])  # shown
    expect(names).to_have_text(['attic', 'studio'])
    expect(first).to_be_focused()

    ui_page.keyboard.press('Escape')
    expect(more).to_be_focused()  # the closed menu gave the focus back
    ui_page.get_by_role('heading', name='Machines', exact=True).focus()
    lb.wait_for_list_poll(ui_page)
    expect(names).to_have_text(['studio', 'attic'])
    expect(lb.panel(ui_page, 'attic')).to_be_visible()


def test_a_phone_needs_no_sideways_scrolling(manager, ui_page):
    """#878: with a machine that waits, the panel and all details open; Accept and Refuse fill the width."""
    ui_page.set_viewport_size(PHONE)
    waiting = lb.FakeWorker(manager, 'a-machine-with-a-rather-long-host-name.example', approval='pending')
    waiting.beat(register=True)
    worker = _machine(manager, 'studio-pc', literal.card(name=CARD), literal.card(key=literal.KEY_2, name=OTHER),
                      alerts=[literal.alert(name=CARD)])
    _rendering(worker, 'A project whose name takes more than one line of a phone')
    lb.open_worker_list(ui_page, manager)
    ui_page.get_by_role('button', name='Add a machine').click()
    expect(ui_page.locator('#add-worker .key')).to_be_visible()
    lb.expand(ui_page, waiting.hostname)
    lb.expand(ui_page, 'studio-pc')

    wider = ui_page.evaluate('''() => [...document.querySelectorAll('main, main *')]
        .filter(e => !e.closest('.table-scroll, .mat-mdc-form-field, .cdk-visually-hidden')
                     && e.getBoundingClientRect().right > innerWidth + 1)
        .map(e => e.tagName + '.' + e.className)''')
    assert wider == []
    assert ui_page.evaluate('document.scrollingElement.scrollWidth') <= PHONE['width']
    accept, refuse = (ui_page.get_by_role('button', name=name).bounding_box() for name in ('Accept', 'Refuse'))
    assert accept['y'] == refuse['y'] and min(accept['height'], refuse['height']) >= 44
    assert refuse['x'] + refuse['width'] - accept['x'] > 280

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Machines page in a real browser against the real manager (#878): what each card renders, a refresh that
disturbs nobody, and a phone.  Its actions are in ``test_worker_admin_actions_browser``.
"""
import pytest
from playwright.sync_api import expect

from workers.models import Project, SupportedBlenderVersion, Worker

from tests.integration.manager import estimate_helpers as estimates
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


def _rendering(worker, project):
    """A frame of an animation of ``project`` that is half done on ``worker``; returns the job."""
    version, _ = SupportedBlenderVersion.objects.get_or_create(
        series='4.5', defaults={'major': 4, 'minor': 5, 'resolved_version': '4.5.3', 'is_default': True})
    asset = estimates.plain_asset(Project.objects.create(name=project, blender_version=version))
    row = estimates.animation(asset, estimates.done(100_000), estimates.rendering(50_000, assigned_worker=worker.row))
    Worker.objects.filter(pk=worker.row.pk).update(status='RENDERING')
    return row.jobs.get(status='RENDERING')


def _name_the_pieces(page, **values):
    """Give the running jobs of the real answer the ``piece`` and ``thumbnail`` a test needs."""
    def handle(route):
        answer = route.fetch()
        rows = answer.json()
        for row in rows:
            for job in row['running_jobs']:
                job.update(values)
        route.fulfill(response=answer, json=rows)

    page.route(f'**{lb.HEARTBEAT}', handle)


def test_a_card_shows_what_it_renders_and_how_far(manager, ui_page):
    """#878: the job the card reports, by its id, with its project, piece and estimated progress; the other card and
    the headline say what they do."""
    worker = _machine(manager, 'studio-pc')
    job = _rendering(worker, 'Lighthouse at dusk')
    worker.store_card_status(literal.stored(
        cards=[literal.card(name=CARD, job_id=job.pk, renderer='BLENDER'),
               literal.card(key=literal.KEY_2, name=OTHER, ticked=False, state='unticked')],
        alerts=[], notices=[], warnings=[]))
    _name_the_pieces(ui_page, piece='Frame 155', thumbnail=None)
    errors = lb.watch_page(ui_page)
    lb.open_worker_list(ui_page, manager)

    expect(ui_page.locator('.sentence')).to_have_text('1 of 1 is online, 1 graphics card is rendering.')
    card = lb.worker_row(ui_page, 'studio-pc')
    expect(card.locator('.state')).to_have_text('Rendering')
    rows = card.locator('app-device-row')
    expect(rows).to_have_count(2)
    expect(rows.nth(0)).to_contain_text(CARD)
    expect(rows.nth(0).get_by_role('link', name='Lighthouse at dusk, frame 155')).to_have_attribute(
        'href', f'/projects/{job.asset.project_id}')
    bar = rows.nth(0).get_by_role('progressbar', name='Progress of Lighthouse at dusk, frame 155')
    expect(bar).to_have_attribute('aria-valuetext', 'estimated 50%')
    expect(rows.nth(1)).to_contain_text(OTHER)
    expect(rows.nth(1)).to_contain_text('switched off for Sethlans')
    assert errors == []


def test_a_refresh_disturbs_neither_open_details_nor_an_open_menu(manager, ui_page):
    """#878: another machine gets an alert, which belongs on top: not while somebody works on a machine."""
    _machine(manager, 'attic')
    studio = _machine(manager, 'studio')
    names = ui_page.locator('.machines h2')
    lb.open_worker_list(ui_page, manager)
    button = ui_page.get_by_role('button', name='Details of attic')
    button.press('Enter')
    change = lb.panel(ui_page, 'attic').get_by_role('button', name='Change')
    change.focus()

    studio.beat(_report(literal.card(name=CARD), alerts=[literal.alert(name=CARD)]))
    expect(lb.worker_row(ui_page, 'studio').locator('.note.alert')).to_be_visible(timeout=lb.POLL_WAIT_MS)
    expect(names).to_have_text(['attic', 'studio'])
    expect(change).to_be_focused()
    expect(button).to_have_attribute('aria-expanded', 'true')

    ui_page.get_by_role('button', name='More for attic').press('Enter')
    rename = ui_page.get_by_role('menuitem', name='Rename')
    expect(rename).to_be_focused()
    lb.wait_for_list_poll(ui_page)
    expect(names).to_have_text(['attic', 'studio'])
    expect(rename).to_be_focused()

    ui_page.keyboard.press('Escape')
    ui_page.get_by_role('heading', name='Machines', exact=True).focus()
    expect(names).to_have_text(['studio', 'attic'], timeout=lb.POLL_WAIT_MS)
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

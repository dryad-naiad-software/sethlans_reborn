# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The page of a new Unreal sequence render in a real browser against the real manager (#880): the start from the
last version, one shot again, the reading of shots, a problem at its place, and the page on a phone.
"""
import pytest
from playwright.sync_api import expect

from shared.unreal.validation import target_sha256
from workers.models import SequenceDiscovery, SequenceSubmission

from . import _manager_worker_list_browser as lb
from . import _sequence_browser as seed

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
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    with lb.served_manager(settings, tmp_path) as base_url:
        yield base_url


def _seed():
    """The seeded version, its reading stored under the key the manager looks readings up by."""
    seeded = seed.seed_mixed_version()
    found = SequenceDiscovery.objects.get()
    found.target_sha256 = target_sha256(found.engine_build, found.map, found.sequence, found.preset)
    found.save(update_fields=['target_sha256'])
    return seeded


def _newest():
    return SequenceSubmission.objects.order_by('-pk').first()


def test_one_shot_again_from_the_project_page_and_a_reload(manager, ui_page):
    """#880: "New version" opens the page with that shot ticked; a reload keeps the entries; the start is stored."""
    seeded = _seed()
    errors = lb.watch_page(ui_page)
    lb.log_in(ui_page, manager)
    ui_page.goto(f'{manager}/projects/{seeded.project_id}')
    ui_page.get_by_role('button', name='Shots, video and sound').click()
    ui_page.locator('app-sequence-shots tr.shot').first.locator('.new-version').click()
    expect(ui_page).to_have_url(
        f'{manager}/projects/{seeded.project_id}/new-render?version={seeded.submission.pk}&shot={seed.DONE_SHOT}')
    expect(ui_page.get_by_role('heading', level=1)).to_have_text('Render sequence')
    expect(ui_page.locator('input[name=map]')).to_have_value(seed.MAP_PATH)
    boxes = ui_page.locator('.shots input[type=checkbox]')
    expect(boxes).to_have_count(2)
    expect(boxes.nth(0)).to_be_checked()
    expect(boxes.nth(1)).not_to_be_checked()
    expect(ui_page.locator('.shots')).to_contain_text(seed.HOSTILE_SHOT)
    assert ui_page.locator('.shots b').count() == 0

    ui_page.locator('.group-size').get_by_role('button', name='Change').click()
    expect(ui_page.locator('.group-size h2')).to_be_focused()
    ui_page.locator('input[formcontrolname=resolutionX]').fill('1920')
    expect(ui_page.locator('p.needs')).to_contain_text('both width and height')
    expect(ui_page.locator('button.start-render')).to_be_disabled()
    ui_page.locator('input[formcontrolname=resolutionY]').fill('1080')
    ui_page.reload()
    expect(ui_page.locator('.group-size')).to_contain_text('1920 x 1080')
    expect(boxes.nth(0)).to_be_checked()

    ui_page.get_by_role('button', name='Start rendering 1 shot').click()
    expect(ui_page).to_have_url(f'{manager}/projects/{seeded.project_id}')
    row = _newest()
    assert (row.pk != seeded.submission.pk, row.selected_shots) == (True, [seed.DONE_SHOT])
    assert (row.map, row.sequence, row.preset) == (seed.MAP_PATH, seed.SEQUENCE_PATH, seed.PRESET_PATH)
    assert errors == []


def test_the_reading_of_new_shots_and_a_frame_range_on_a_phone(manager, ui_page):
    """#880: other values are read by a machine while the page waits; a range starts; everything fits 390 px."""
    seeded = _seed()
    ui_page.set_viewport_size({'width': 390, 'height': 800})
    lb.log_in(ui_page, manager)
    ui_page.goto(f'{manager}/projects/{seeded.project_id}')
    ui_page.get_by_role('button', name='Render sequence').click()
    expect(ui_page).to_have_url(f'{manager}/projects/{seeded.project_id}/new-render')

    def fits():
        return ui_page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')

    expect(ui_page.locator('input[name=map]')).to_have_value(seed.MAP_PATH)
    assert fits()
    ui_page.locator('input[name=map]').fill('/Game/Maps/Night.Night')
    # The page says that it waits as soon as the button is pressed; the reading exists once the manager has answered.
    with ui_page.expect_response(lambda answer: answer.request.method == 'POST'
                                 and answer.url.endswith('/api/sequence-discoveries/')):
        ui_page.get_by_role('button', name='Read shots').click()
    expect(ui_page.locator('.discovery-status')).to_contain_text('Waiting for a machine')
    assert SequenceDiscovery.objects.filter(map='/Game/Maps/Night.Night', status='QUEUED').count() == 1
    assert fits()

    ui_page.get_by_text('Frame range', exact=True).click()
    ui_page.locator('input[formcontrolname=frameStart]').fill('2')
    ui_page.locator('input[formcontrolname=frameEnd]').fill('5')
    for group in ('size', 'video', 'quality', 'machines'):
        ui_page.locator(f'.group-{group}').get_by_role('button', name='Change').click()
    ui_page.get_by_text('Draft: quicker, lower quality').click()
    assert fits()
    ui_page.get_by_role('button', name='Start rendering 4 frames').click()
    expect(ui_page).to_have_url(f'{manager}/projects/{seeded.project_id}')
    row = _newest()
    assert (row.map, row.frame_start, row.frame_end) == ('/Game/Maps/Night.Night', 2, 5)

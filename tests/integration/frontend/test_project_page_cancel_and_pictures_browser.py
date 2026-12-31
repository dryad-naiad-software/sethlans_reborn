# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The project page against the real manager: Cancel and "Try again" (#874), and the larger picture (#873)."""
import io

import pytest
from django.core.files.base import ContentFile
from PIL import Image
from playwright.sync_api import expect

from workers.models import Animation, Job, JobStatus

from . import _manager_worker_list_browser as lb
from .test_project_page_browser import _animation, _open, _top, asset, chromium, manager, ui_page

__all__ = ['asset', 'chromium', 'manager', 'ui_page']
pytestmark = lb.needs_built_frontend
NATURAL_WIDTH = 'image => image.naturalWidth'


@pytest.fixture(autouse=True)
def folders(settings, tmp_path):
    settings.MEDIA_ROOT, settings.LARGE_PICTURE_ROOT = str(tmp_path / 'media'), tmp_path / 'large'


def _store(name, content=None, size=(1600, 900)):
    if content is None:
        buffer = io.BytesIO()
        Image.new('RGB', size, (200, 10, 10)).save(buffer, format='PNG')
        content = buffer.getvalue()
    return Job._meta.get_field('output_file').storage.save(name, ContentFile(content))


def _finished_frame(row, output):
    Job.objects.filter(animation=row, status=JobStatus.DONE).update(
        output_file=output, thumbnail=_store('small.png', size=(256, 144)))


def _statuses(row):
    return list(Job.objects.filter(animation=row).order_by('pk').values_list('status', flat=True))


def test_cancel_keeps_the_finished_frames_and_try_again_renders_the_rest(manager, asset, ui_page):
    """#874: the question, both of its answers, the state on the page and in the database, and the way back."""
    row = _animation(asset, 'Final', JobStatus.DONE, JobStatus.RENDERING, JobStatus.QUEUED, status=JobStatus.RENDERING)
    output = _store('f1.png')
    _finished_frame(row, output)
    _open(ui_page, manager, asset)
    dialog = ui_page.locator('mat-dialog-container')
    for answer in ('Keep it going', 'Cancel render'):
        ui_page.get_by_role('button', name='More for Final').click()
        ui_page.get_by_role('menuitem', name='Cancel').click()
        expect(dialog).to_contain_text('Cancel "Final"? What renders now is stopped. Finished frames stay.')
        dialog.get_by_role('button', name=answer).click()
        expect(dialog).to_have_count(0)
        if answer == 'Keep it going':
            assert _statuses(row) == [JobStatus.DONE, JobStatus.RENDERING, JobStatus.QUEUED]
    facts = ui_page.locator('app-render-facts')
    expect(facts).to_contain_text('Canceled')
    expect(facts.locator('dl')).to_contain_text('1 of 3')
    expect(ui_page.locator('app-large-picture .small')).to_be_visible()
    assert _statuses(row) == [JobStatus.DONE, JobStatus.CANCELED, JobStatus.CANCELED]
    assert Job.objects.get(animation=row, status=JobStatus.DONE).output_file.name == output

    ui_page.locator('app-top-render').get_by_role('button', name='Try again').click()
    expect(ui_page.locator('mat-snack-bar-container').last).to_contain_text('Missing parts wait to be rendered again')
    expect(facts).not_to_contain_text('Canceled')
    expect(_top(ui_page)).to_have_text('Final')
    assert _statuses(row) == [JobStatus.DONE, JobStatus.QUEUED, JobStatus.QUEUED]
    assert Animation.objects.get(pk=row.pk).status != JobStatus.CANCELED


def test_the_larger_picture_of_a_finished_frame_arrives(manager, asset, ui_page):
    """#873: the manager makes it from the real file; it lies over the small preview."""
    row = _animation(asset, 'Final', JobStatus.DONE, status=JobStatus.DONE)
    _finished_frame(row, _store('f1.png'))
    with ui_page.expect_response(lambda response: '/large/' in response.url) as answer:
        _open(ui_page, manager, asset)
    assert (answer.value.status, answer.value.headers['content-type']) == (200, 'image/jpeg')
    sharp = ui_page.locator('app-large-picture .sharp')
    expect(sharp).to_be_visible()
    assert sharp.evaluate(NATURAL_WIDTH) == 1280
    assert ui_page.locator('app-large-picture .small').evaluate(NATURAL_WIDTH) == 256


def test_the_small_preview_stays_where_there_is_no_larger_picture(manager, asset, ui_page):
    """#873: an EXR has none; nothing is asked for."""
    asked = []
    ui_page.on('request', lambda request: '/large/' in request.url and asked.append(request.url))
    row = _animation(asset, 'Final', JobStatus.DONE, status=JobStatus.DONE)
    _finished_frame(row, _store('f1.exr', b'\x76\x2f\x31\x01' + bytes(64)))
    _open(ui_page, manager, asset)
    small = ui_page.locator('app-large-picture .small')
    expect(small).to_be_visible()
    ui_page.wait_for_timeout(1000)
    assert small.evaluate(NATURAL_WIDTH) == 256
    assert asked == [] and ui_page.locator('app-large-picture .sharp').count() == 0

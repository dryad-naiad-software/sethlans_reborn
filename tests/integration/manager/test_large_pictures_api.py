# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Integration tests for the larger picture of a finished result (#873): where, for whom, and while things change."""

import io
import os

import pytest
from django.core.files.base import ContentFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from drf_spectacular.generators import SchemaGenerator
from PIL import Image
from rest_framework.test import APIClient

from workers.models import AnimationFrame, Job, TiledJob
from workers.services import large_pictures

from .accounts.helpers import client_token_client, make_project, make_user, sign_in
from .estimate_helpers import add_pieces, animation, done, plain_asset, tiled_job, waiting
from .test_project_cards import PROJECTS, put, single

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('fixed_clock')]
RED, BLUE = (200, 10, 10), (10, 10, 200)


@pytest.fixture(autouse=True)
def folders(settings, tmp_path):
    settings.MEDIA_ROOT, settings.LARGE_PICTURE_ROOT = str(tmp_path / 'media'), tmp_path / 'large'


def _store(name, colour=RED, size=(1600, 900)):
    buffer = io.BytesIO()
    Image.new('RGB', size, colour).save(buffer, format='PNG')
    storage = Job._meta.get_field('output_file').storage
    storage.delete(name)
    assert storage.save(name, ContentFile(buffer.getvalue())) == name
    return name


def _strip(client, asset, kind, row):
    answer = client.get(f'{PROJECTS}{asset.project_id}/renders/{kind}/{row.pk}/pictures/')
    assert answer.status_code == 200, answer.data
    return [picture['large'] for picture in answer.data['pictures']]


def _colour(answer):
    assert (answer.status_code, answer['Content-Type']) == (200, 'image/jpeg'), answer.content
    with Image.open(io.BytesIO(answer.content)) as image:
        assert image.size == (1280, 720)
        return image.convert('RGB').getpixel((640, 360))


def _is(colour, wanted):
    return all(abs(is_now - was) <= 3 for is_now, was in zip(colour, wanted, strict=True))


@pytest.fixture
def frame(admin_client, asset):
    """``(job, address)`` of an animation with one finished red frame."""
    row = animation(asset, done(5, start_frame=1, end_frame=1, output_file=_store('f1.png')), *waiting(1))
    address, = _strip(admin_client, asset, 'animation', row)
    return Job.objects.get(animation=row, status='DONE'), address


def test_every_kind_of_render(admin_client, asset):
    """#873: a frame, a joined frame, a tiled and a single image; each address gives its own picture."""
    frames = animation(asset, *(done(5, start_frame=number, end_frame=number, output_file=_store(f'f{number}.png', colour))
                                for number, colour in ((1, RED), (2, BLUE))))
    red, blue = _strip(admin_client, asset, 'animation', frames)
    assert _is(_colour(admin_client.get(red)), RED) and _is(_colour(admin_client.get(blue)), BLUE)
    grid = animation(asset, tiling_config='2x2', name='Grid')
    joined = AnimationFrame.objects.create(animation=grid, frame_number=1, status='DONE', output_file=_store('j.png', BLUE))
    add_pieces(asset, [done(5, animation_frame=joined, output_file=_store('tile.png'))] * 4, animation=grid)
    tiles = put(tiled_job(asset, done(5)), 'DONE', ended=5, output_file=_store('t.png', BLUE))
    image = single(asset, 'DONE', ended=5, output_file=_store('s.png', BLUE))
    for kind, row in (('animation', grid), ('tiled', tiles), ('single', image)):
        address, = _strip(admin_client, asset, kind, row)
        assert _is(_colour(admin_client.get(address)), BLUE), kind


def test_none_for_what_cannot_be_read(admin_client, asset):
    """#873: an EXR, a picture far too tall and a missing file have no address, and asking gives 404."""
    storage = Job._meta.get_field('output_file').storage
    storage.save('f1.exr', ContentFile(b'\x76\x2f\x31\x01' + bytes(64)))
    names = ['f1.exr', _store('f2.png', size=(10, 170)), 'gone.png', '']
    row = animation(asset, *(done(5, start_frame=number, end_frame=number, output_file=name)
                             for number, name in enumerate(names, start=1)))
    assert _strip(admin_client, asset, 'animation', row) == [None] * 4
    for job in Job.objects.filter(animation=row):
        answer = admin_client.get(f'{PROJECTS}{asset.project_id}/renders/animation/{row.pk}/pictures/{job.pk}/large/')
        assert (answer.status_code, answer['Cache-Control']) == (404, 'private, no-cache')


def test_a_result_that_cannot_be_opened_for_a_moment(admin_client, asset, frame, mocker):
    """#873: 404 without a path, no address in the strip, and the picture as soon as the file opens again."""
    job, address = frame
    large_pictures._header_is_usable.cache_clear()
    path = job.output_file.path
    opened = mocker.patch.object(large_pictures.Image, 'open', side_effect=PermissionError(13, 'busy', path))
    answer = admin_client.get(address)
    assert (answer.status_code, answer.json()) == (404, {'detail': 'There is no large picture of this.'})
    assert _strip(admin_client, asset, 'animation', job.animation) == [None]
    mocker.stop(opened)
    assert _is(_colour(admin_client.get(address)), RED)


def test_only_pictures_of_that_render(admin_client, asset, frame):
    """#873: another render's frame, one not finished, a tile, a wrong id: 404."""
    job, _address = frame
    other = animation(asset, done(5, output_file=_store('o.png')), name='Other')
    tiles = tiled_job(asset, done(5, output_file='o.png'))
    TiledJob.objects.filter(pk=tiles.pk).update(status='ASSEMBLING', output_file='o.png')
    base = f'{PROJECTS}{asset.project_id}/renders/'
    waits = Job.objects.get(animation=job.animation_id, status='QUEUED')
    Job.objects.filter(pk=waits.pk).update(output_file='o.png')
    for rest in (f'animation/{job.animation_id}/pictures/{Job.objects.get(animation=other).pk}',
                 f'animation/{job.animation_id}/pictures/{waits.pk}', f'animation/{job.animation_id}/pictures/{10 ** 30}',
                 f'animation/{job.animation_id}/pictures/abc', f'tiled/{tiles.pk}/pictures/{tiles.pk}',
                 f'tiled/{tiles.pk}/pictures/{tiles.jobs.get().pk}', f'animation/{10 ** 6}/pictures/{job.pk}'):
        assert admin_client.get(f'{base}{rest}/large/').status_code == 404, rest


def test_who_may_see_it(admin_client, default_version, worker_with_token):
    """#873: as /media/: the owner and admins; 404 for somebody else; no worker and no connected computer."""
    ann, bob = make_user('ann'), make_user('bob')
    asset = plain_asset(make_project(ann))
    image = single(asset, 'DONE', ended=5, output_file=_store('s.png'))
    address, = _strip(admin_client, asset, 'single', image)
    seen = [sign_in(ann).get(address), admin_client.get(address)]
    assert [answer.status_code for answer in seen] == [200, 200]
    assert {answer['Cache-Control'] for answer in seen} == {'private, no-cache'}
    assert {answer['X-Content-Type-Options'] for answer in seen} == {'nosniff'}
    theirs = sign_in(bob).get(address, HTTP_IF_NONE_MATCH=seen[0]['ETag'])
    assert theirs.status_code == 404
    refused = [client.get(address, HTTP_IF_NONE_MATCH=seen[0]['ETag']).status_code for client in (
        worker_with_token[1], client_token_client(ann, 'blender'), client_token_client(ann, 'unreal'), APIClient())]
    assert refused[:3] == [403, 403, 403] and refused[3] in (401, 403)


def test_a_browser_that_has_it_already(admin_client, frame):
    """#873: 304 for the same state, whatever pictures the caller takes; a frame rendered again gives the new one."""
    job, address = frame
    first = admin_client.get(address, HTTP_ACCEPT='image/avif,image/png')
    assert _is(_colour(first), RED)
    again = admin_client.get(address, HTTP_IF_NONE_MATCH=first['ETag'])
    assert (again.status_code, again.content, again['Cache-Control']) == (304, b'', 'private, no-cache')
    os.utime(job.output_file.storage.path(_store('f1.png', BLUE)), ns=(1, 1))
    new = admin_client.get(address, HTTP_IF_NONE_MATCH=first['ETag'])
    assert _is(_colour(new), BLUE) and new['ETag'] != first['ETag']


@pytest.mark.parametrize('change, status', [
    (lambda job: job.delete(), 404),
    (lambda job: Job.objects.filter(pk=job.pk).update(status='QUEUED', output_file=''), 404),
    (lambda job: Job.objects.filter(pk=job.pk).update(output_file=_store('f1_new.png', BLUE)), 503),
    (lambda job: os.utime(job.output_file.storage.path(_store('f1.png', BLUE)), ns=(1, 1)), 503),
], ids=['deleted', 'queued-again', 'another-file', 'the-same-name'])
def test_it_changes_while_the_picture_is_made(admin_client, frame, mocker, change, status):
    """#873: the old picture is not given any more; the next request sees what is there now."""
    job, address = frame
    real = large_pictures._make

    def make(file):
        made = real(file)
        change(job)
        return made
    mocker.patch.object(large_pictures, '_make', make)
    assert admin_client.get(address).status_code == status
    mocker.patch.object(large_pictures, '_make', real)
    answer = admin_client.get(address)
    assert answer.status_code == 404 if status == 404 else _is(_colour(answer), BLUE)


def test_another_picture_is_being_made(admin_client, frame, monkeypatch):
    """#873: 503 with the seconds to wait; one that is made already is given at once."""
    _job, address = frame
    with large_pictures._my_turn():
        monkeypatch.setattr(large_pictures, 'WAIT_SECONDS', 0)
        answer = admin_client.get(address)
        assert (answer.status_code, answer['Cache-Control']) == (503, 'private, no-cache')
        assert answer['Retry-After'].isdigit()
    assert admin_client.get(address).status_code == 200
    with large_pictures._my_turn():
        assert admin_client.get(address).status_code == 200


def test_the_cost(admin_client, asset):
    """#873: the queries do not grow with the frames, and nothing is written to the database."""
    counts = []
    for number in (2, 40):
        row = animation(asset, *(done(5, start_frame=frame, end_frame=frame, output_file=_store(f'f{frame}.png', size=(8, 8)))
                                 for frame in range(1, number + 1)), name=f'Film{number}')
        address = _strip(admin_client, asset, 'animation', row)[0]
        with CaptureQueriesContext(connection) as queries:
            assert admin_client.get(address).status_code == 200
        assert not [query for query in queries if query['sql'].startswith(('INSERT', 'UPDATE', 'DELETE'))]
        counts.append(len(queries))
    assert counts[0] == counts[1]


def test_the_schema():
    """#873: a picture, and each other answer is said."""
    paths = SchemaGenerator().get_schema(request=None, public=True)['paths']
    route = paths['/api/projects/{id}/renders/{kind}/{render_id}/pictures/{picture_id}/large/']['get']
    assert set(route['responses']) == {'200', '304', '404', '503'}
    assert set(route['responses']['200']['content']) == {'image/jpeg'}
    assert set(route['responses']['503']['headers']) == {'Retry-After'}

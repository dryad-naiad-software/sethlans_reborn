# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for the small preview picture of a finished sequence piece (#861): when it is made and from
which frame, who may see it, what gets none, and that it goes with its frames.
"""

import io
import os
from datetime import timedelta
from unittest import mock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image

from workers import image_utils, video_queue, video_startup
from workers.models import Job, Project, SequenceFrame, SequenceSubmission
from workers.models.upload_paths_sequence import checked_path
from workers.services import sequence_previews
from workers.services.project_delete import delete_project
from workers.services.sequence_delete import delete_submission

from ..accounts.helpers import make_user, sign_in
from ..file_answers import close_file_answer
from ..unreal_pilot_helpers import JOBS
from .build_helpers import manual_queue
from .submission_helpers import EXR_MAGIC, SIZE, SUBMISSIONS, claimed_piece, piece_body, png_file, post_piece, upload_frame

pytestmark = pytest.mark.django_db

RED, BLUE = (200, 10, 10), (10, 10, 200)


@pytest.fixture
def queue():
    with manual_queue():
        yield


def _coloured(colour):
    buffer = io.BytesIO()
    Image.new('RGB', tuple(SIZE), colour).save(buffer, format='PNG')
    return SimpleUploadedFile('frame.png', buffer.getvalue())


def _finish(client, job, capture):
    """Upload every kept frame, the last one blue and the others red, and send the piece's result."""
    for frame in range(job.start_frame, job.end_frame + 1):
        assert upload_frame(client, job, frame, _coloured(BLUE if frame == job.end_frame else RED)).status_code == 200
    with capture(execute=True):
        assert post_piece(client, job, piece_body(job)).data == {'status': 'DONE', 'frames': 10}


@pytest.fixture
def finished(admin_client, unreal, worker_with_token, queue, django_capture_on_commit_callbacks):
    """``(submission, piece)``: DONE, its preview still waiting in the queue."""
    submission, job = claimed_piece(admin_client, unreal, *worker_with_token, sound=False)
    _finish(worker_with_token[1], job, django_capture_on_commit_callbacks)
    return submission, job


def _make():
    assert video_queue.run_pending_for_tests() == 1


def _path(job):
    """The absolute path of the piece's preview, or ``None``."""
    name = Job.objects.values_list('thumbnail', flat=True).get(pk=job.pk)
    return checked_path(Job._meta.get_field('thumbnail').storage, name) if name else None


def _version_folder(settings, submission):
    return os.path.join(settings.MEDIA_ROOT, 'sequences', str(submission.project_id), str(submission.pk))


def test_the_last_kept_frame_after_the_answer(finished, admin_client, unreal):
    """#861: nothing is made within the worker's request; then one picture as Blender's, on the project's card."""
    assert _path(finished[1]) is None
    _make()
    with Image.open(_path(finished[1])) as image:
        assert (image.format, image.size) == ('PNG', (256, 144))
        assert image.convert('RGB').getpixel((128, 72)) == BLUE
    assert list(Job.objects.filter(thumbnail__gt='')) == [finished[1]]  # no memory test, no shot discovery
    card = admin_client.get(f'/api/projects/{unreal.project_id}/').data['current_render']
    assert card['thumbnail'].endswith(f'/previews/{finished[1].pk}.png')


def test_a_larger_picture_of_the_piece(finished, admin_client, unreal, settings, tmp_path):
    """#873: the same frame as the preview, its last one, before the preview is there too."""
    settings.LARGE_PICTURE_ROOT = tmp_path / 'large'
    url = f'/api/projects/{unreal.project_id}/renders/sequence/{finished[0].pk}/pictures/'
    picture, = admin_client.get(url).data['pictures']
    answer = admin_client.get(picture['large'])
    assert (answer.status_code, picture['frame'], picture['thumbnail']) == (200, finished[1].end_frame, None)
    with Image.open(io.BytesIO(answer.content)) as image:
        assert image.size == tuple(SIZE) and image.getpixel((5, 5))[2] > 190 > 20 > image.getpixel((5, 5))[0]


def test_who_may_see_it(finished, unreal, worker_with_token):
    """#861: the project's owner and admins, as every other file under /media/."""
    _make()
    owner = make_user('ann')
    Project.objects.filter(pk=unreal.project_id).update(owner=owner)
    url = '/media/' + Job.objects.get(pk=finished[1].pk).thumbnail.name

    def status(client):
        response = client.get(url)
        close_file_answer(response)
        return response.status_code

    people = (owner, make_user('boss', staff=True), make_user('bob'))
    assert [status(sign_in(user)) for user in people] == [200, 200, 404]
    assert status(worker_with_token[1]) == 401


def test_exr_frames_get_none(admin_client, unreal, worker_with_token, queue, django_capture_on_commit_callbacks):
    """#861: a format the manager cannot read queues nothing."""
    client = worker_with_token[1]
    _, job = claimed_piece(admin_client, unreal, *worker_with_token, sound=False)
    Job.objects.filter(pk=job.pk).update(render_settings={**job.render_settings, 'unreal.output_format': 'EXR'})
    for frame in range(job.start_frame, job.end_frame + 1):
        assert upload_frame(client, job, frame, SimpleUploadedFile('f.exr', EXR_MAGIC + b'x')).status_code == 200
    with django_capture_on_commit_callbacks(execute=True):
        assert post_piece(client, job, piece_body(job)).status_code == 200
    assert video_queue.run_pending_for_tests() == 0


def _jpeg():
    buffer = io.BytesIO()
    Image.new('RGB', tuple(SIZE)).save(buffer, format='JPEG')
    return buffer.getvalue()


@pytest.mark.parametrize('content, max_pixels', [
    (None, None), (_jpeg(), None), (png_file().read()[:60], None), (png_file().read(), 64 * 36 - 1),
    (png_file((1, 2000)).read(), None),
], ids=['missing', 'not-a-png', 'cut-off', 'too-many-pixels', 'too-tall'])
def test_a_frame_that_cannot_be_used(finished, monkeypatch, content, max_pixels):
    """#861, #660: no preview and one log line; the piece stays DONE and nothing is left behind."""
    path = SequenceFrame.objects.get(frame_number=finished[1].end_frame).file.path
    os.remove(path)
    if content is not None:
        with open(path, 'wb') as handle:
            handle.write(content)
    if max_pixels:
        monkeypatch.setattr(sequence_previews, 'MAX_PIXELS', max_pixels)
    with mock.patch.object(image_utils, 'logger') as log:
        _make()
    assert len(log.method_calls) == 1
    assert _path(finished[1]) is None and Job.objects.get(pk=finished[1].pk).status == 'DONE'
    assert not os.path.exists(os.path.join(os.path.dirname(path), '..', '..', 'previews'))


@pytest.mark.parametrize('what', ['version', 'project', 'job'])
def test_deleted_while_the_preview_is_made(finished, settings, monkeypatch, django_capture_on_commit_callbacks, what):
    """#861: the new file is removed again, and a version's or project's folder does not come back."""
    submission, job = finished
    deletes = {'version': lambda: delete_submission(submission.pk),
               'project': lambda: delete_project(submission.project_id), 'job': job.delete}

    def meanwhile(*args, **kwargs):
        content = image_utils.generate_thumbnail(*args, **kwargs)
        with django_capture_on_commit_callbacks(execute=True):
            deletes[what]()
        return content

    monkeypatch.setattr(sequence_previews, 'generate_thumbnail', meanwhile)
    folder = _version_folder(settings, submission)
    _make()
    if what == 'job':
        assert os.listdir(os.path.join(folder, 'previews')) == []
    else:
        assert not os.path.exists(folder if what == 'version' else os.path.dirname(folder))


def test_it_goes_with_the_version(finished, admin_client, django_capture_on_commit_callbacks):
    """#861: deleting the version removes the preview with the frames."""
    _make()
    path = _path(finished[1])
    assert os.path.isfile(path)
    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(f'{SUBMISSIONS}{finished[0].pk}/').status_code == 204
    assert not os.path.exists(path)


def test_it_goes_with_the_job(finished, admin_client, django_capture_on_commit_callbacks):
    """#861: a deleted job leaves its frames in the version, but no preview nothing refers to."""
    _make()
    path = _path(finished[1])
    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(f'{JOBS}{finished[1].pk}/').status_code == 204
    assert not os.path.exists(path) and SequenceFrame.objects.count() == 10


@pytest.mark.parametrize('address', ['job', 'shot'])
def test_no_old_preview_on_a_piece_rendered_again(finished, admin_client, django_capture_on_commit_callbacks, address):
    """#861: both ways to queue a failed piece again clear the picture and its file."""
    submission, job = finished
    _make()
    path = _path(job)
    Job.objects.filter(pk=job.pk).update(status='ERROR')
    submission.shots.filter(index=1).update(status='ERROR')
    url = f'{JOBS}{job.pk}/requeue/' if address == 'job' else f'{SUBMISSIONS}{submission.pk}/shots/1/rerender/'
    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.post(url).status_code == 200
    assert _path(job) is None and not os.path.exists(path)
    assert Job.objects.get(pk=job.pk).status == 'QUEUED'


@pytest.mark.parametrize('ended, frame_format, thumbnail, queued', [
    (timedelta(hours=23), 'PNG', None, True), (timedelta(hours=25), 'PNG', None, False),
    (timedelta(hours=1), 'EXR', None, False), (timedelta(hours=1), 'PNG', 'made.png', False),
], ids=['lost', 'older', 'exr', 'has-one'])
def test_a_start_makes_up_lost_previews(finished, ended, frame_format, thumbnail, queued):
    """#861: pieces of the last day that lost their preview to a stop are queued, after everything else."""
    submission, job = finished
    Job.objects.filter(pk=job.pk).update(completed_at=timezone.now() - ended, thumbnail=thumbnail)
    SequenceSubmission.objects.filter(pk=submission.pk).update(frame_format=frame_format)
    video_queue.stop_for_tests()  # the stop: what waited is forgotten
    waiting = (submission.pk, None, 'video')
    with mock.patch.object(video_queue, 'start', side_effect=video_queue.start_manual_for_tests), \
            mock.patch.object(video_startup, 'queue_pending', side_effect=lambda: video_queue.enqueue(waiting)):
        video_startup.on_server_start()
    keys = [video_queue._take(block=False) for _ in range(video_queue._tasks.qsize())]
    assert keys == [waiting] + [(video_queue.PREVIEW, job.pk)] * queued

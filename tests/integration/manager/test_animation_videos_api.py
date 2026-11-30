# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests of the writes of ``/api/animation-videos/`` (video-output
spec VO-VID-5, VO-VID-6; review items).  The download and the route checks
are in ``test_animation_video_download.py``.

* Make another video: 201 ``ASSEMBLING`` and one build start on commit on a
  DONE animation; 409 when the animation is not DONE or another video is
  being built; 400 for HDR output, a bad rate, FFmpeg not ready, or a
  preset, container or codec that is not text; 404 for an unknown
  animation.  Locks the Animation row before the video row.
* Retry only from ``ERROR``, 409 while another video builds or while the
  animation is not DONE; the file at the video's name goes on commit.
* Delete refused while ``ASSEMBLING``; otherwise the row goes and, after
  commit, its file, the file at its VO-VID-10 name and the emptied
  ``videos/<id>/`` folder; all kept on rollback.

The build thread is patched (``video_assembler.start_build``).
"""

import pytest
from django.db import transaction

from workers.models import AnimationVideo
from workers.services import animation_video_writes as writes

from .animation_video_helpers import VIDEOS, make_animation, make_video, store_video, video_lock_order
from .sequence.submission_helpers import ffmpeg_ready, ffmpeg_state

pytestmark = pytest.mark.django_db

NEW = {'preset': 'custom', 'container': 'webm', 'codec': 'libvpx-vp9', 'crf': 31, 'framerate': 30}


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    root = tmp_path / 'media'
    root.mkdir()
    settings.MEDIA_ROOT = str(root)
    return root


@pytest.fixture
def start(mocker):
    return mocker.patch('workers.video_assembler.start_build')


class TestCreate:

    def test_vo_vid_5_a_done_animation_gets_an_assembling_video_and_one_start_on_commit(
            self, admin_client, project, asset, start, django_capture_on_commit_callbacks):
        animation = make_animation(project, asset)
        make_video(animation, 'DONE')
        with ffmpeg_ready(), django_capture_on_commit_callbacks(execute=True):
            response = admin_client.post(VIDEOS, {'animation': animation.pk, 'video_settings': NEW}, format='json')
        assert response.status_code == 201, response.data
        assert (response.data['status'], response.data['animation'], response.data['download_url']) == (
            'ASSEMBLING', animation.pk, None)
        assert response.data['settings'] == NEW
        start.assert_called_once_with(response.data['id'])

    @pytest.mark.parametrize('case, code, text', [
        ('not_done', 409, writes.NOT_DONE),
        ('pending', 409, writes.BUILDING),
        ('assembling', 409, writes.BUILDING),
        ('hdr', 400, 'not available for OPEN_EXR'),
        ('bad_rate', 400, 'Framerate must be'),
        ('ffmpeg_not_ready', 400, 'video_assembly_unavailable'),
        ('unknown', 404, writes.ANIMATION_GONE),
    ], ids=lambda value: value if isinstance(value, str) and len(value) < 20 else None)
    def test_vo_vid_5_refusals(self, admin_client, project, asset, start, case, code, text):
        animation = make_animation(project, asset, status='RENDERING' if case == 'not_done' else 'DONE',
                                   file_format='OPEN_EXR' if case == 'hdr' else 'PNG')
        if case in ('pending', 'assembling'):
            make_video(animation, case.upper())
        body = {'animation': animation.pk + (99 if case == 'unknown' else 0),
                'video_settings': dict(NEW, framerate=True) if case == 'bad_rate' else NEW}
        with ffmpeg_state('installing' if case == 'ffmpeg_not_ready' else 'ready'):
            response = admin_client.post(VIDEOS, body, format='json')
        assert response.status_code == code and text in str(response.data), response.data
        # A PENDING video of a DONE animation is an orphan: it is claimed (review conc 5), never a second build.
        assert AnimationVideo.objects.filter(status='ASSEMBLING').count() == (case in ('pending', 'assembling'))
        assert AnimationVideo.objects.count() == (1 if case in ('pending', 'assembling') else 0)

    def test_vo_vid_5_locks_the_animation_row_before_the_video_row(self, admin_client, project, asset, start):
        animation = make_animation(project, asset)
        with ffmpeg_ready():
            assert video_lock_order(lambda: admin_client.post(
                VIDEOS, {'animation': animation.pk, 'video_settings': NEW}, format='json'), animation.pk) == 1


class TestRetry:

    def test_vo_vid_6_retry_from_error_rebuilds_with_the_same_name(
            self, admin_client, project, asset, media, start, django_capture_on_commit_callbacks):
        animation = make_animation(project, asset)
        video = make_video(animation, 'ERROR')
        AnimationVideo.objects.filter(pk=video.pk).update(error='boom')
        name = store_video(media, animation, video)
        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.post(f'{VIDEOS}{video.pk}/retry/')
        assert response.status_code == 200, response.data
        video.refresh_from_db()
        assert (video.status, video.error, video.file.name) == ('ASSEMBLING', '', '')
        assert not (media / name).exists()
        start.assert_called_once_with(video.pk)

    @pytest.mark.parametrize('status', ['PENDING', 'ASSEMBLING', 'DONE'])
    def test_vo_vid_6_retry_only_from_error(self, admin_client, project, asset, start, status):
        video = make_video(make_animation(project, asset), status)
        response = admin_client.post(f'{VIDEOS}{video.pk}/retry/')
        assert (response.status_code, response.data) == (400, {'error': writes.NOT_ERROR})
        start.assert_not_called()

    def test_vo_vid_6_retry_refused_while_another_video_builds(self, admin_client, project, asset, start):
        animation = make_animation(project, asset)
        failed = make_video(animation, 'ERROR')
        make_video(animation, 'ASSEMBLING')
        response = admin_client.post(f'{VIDEOS}{failed.pk}/retry/')
        assert (response.status_code, response.data) == (409, {'error': writes.BUILDING})
        failed.refresh_from_db()
        assert failed.status == 'ERROR'

    def test_django_review_retry_refused_while_the_animation_is_not_done(self, admin_client, project, asset, start):
        video = make_video(make_animation(project, asset, status='RENDERING'), 'ERROR')
        response = admin_client.post(f'{VIDEOS}{video.pk}/retry/')
        assert (response.status_code, response.data) == (409, {'error': writes.NOT_DONE})
        video.refresh_from_db()
        assert video.status == 'ERROR'

    def test_conc_4_the_retry_answer_is_read_inside_its_transaction(self, admin_client, project, asset, start):
        """A video deleted right after the retry commits must not turn the 200 into a 500."""
        video = make_video(make_animation(project, asset), 'ERROR')
        real = writes._outcome

        def deleted_after_commit(result):
            AnimationVideo.objects.filter(pk=video.pk).delete()  # between the commit and the answer
            return real(result)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(writes, '_outcome', deleted_after_commit)
            response = admin_client.post(f'{VIDEOS}{video.pk}/retry/')
        assert (response.status_code, response.data['status']) == (200, 'ASSEMBLING')

    def test_vo_vid_6_retry_locks_the_animation_row_before_the_video_row(self, admin_client, project, asset, start):
        video = make_video(make_animation(project, asset), 'ERROR')
        assert video_lock_order(lambda: admin_client.post(f'{VIDEOS}{video.pk}/retry/'), video.animation_id) == 1


class TestDelete:

    def test_vo_vid_6_delete_refused_while_assembling(self, admin_client, project, asset):
        video = make_video(make_animation(project, asset), 'ASSEMBLING')
        response = admin_client.delete(f'{VIDEOS}{video.pk}/')
        assert (response.status_code, response.data) == (409, {'error': writes.DELETE_BUILDING})
        assert AnimationVideo.objects.filter(pk=video.pk).exists()

    def test_vo_vid_6_delete_removes_the_row_then_the_file_after_commit(
            self, admin_client, project, asset, media, django_capture_on_commit_callbacks):
        animation = make_animation(project, asset)
        video = make_video(animation, 'DONE')
        name = store_video(media, animation, video)
        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            assert video_lock_order(lambda: admin_client.delete(f'{VIDEOS}{video.pk}/'), animation.pk) == 1
        assert not AnimationVideo.objects.filter(pk=video.pk).exists()
        assert (media / name).exists()  # kept until the commit
        for callback in callbacks:
            callback()
        assert not (media / name).exists()
        assert not (media / name).parent.exists() and (media / name).parent.parent.is_dir()  # Django review 5

    def test_conc_1_an_error_row_loses_a_file_left_at_its_name(
            self, admin_client, project, asset, media, django_capture_on_commit_callbacks):
        """A record step that failed after the move: the row has no file, the name has one."""
        animation = make_animation(project, asset)
        video = make_video(animation, 'ERROR')
        name = store_video(media, animation, video)
        AnimationVideo.objects.filter(pk=video.pk).update(file='')
        (media / name).parent.joinpath('other.txt').write_bytes(b'kept')
        with django_capture_on_commit_callbacks(execute=True):
            assert admin_client.delete(f'{VIDEOS}{video.pk}/').status_code == 204
        assert not (media / name).exists() and (media / name).parent.joinpath('other.txt').exists()

    def test_vo_vid_6_a_rolled_back_delete_keeps_the_row_and_the_file(
            self, project, asset, media, django_capture_on_commit_callbacks):
        animation = make_animation(project, asset)
        video = make_video(animation, 'ERROR')
        name = store_video(media, animation, video)
        with django_capture_on_commit_callbacks(execute=True) as callbacks, pytest.raises(RuntimeError):
            with transaction.atomic():
                writes.delete_video(video)
                raise RuntimeError('rolled back')
        assert callbacks == [] and AnimationVideo.objects.filter(pk=video.pk).exists() and (media / name).exists()


@pytest.mark.parametrize('field, value', [
    ('preset', ['web_h264']), ('preset', {'a': 1}), ('container', ['mp4']), ('codec', {'x': 'libx264'}),
], ids=['preset-list', 'preset-object', 'container-list', 'codec-object'])
def test_security_review_a_name_that_is_not_text_is_a_400(admin_client, project, asset, start, field, value):
    animation = make_animation(project, asset)
    settings = dict(NEW, **{field: value})
    with ffmpeg_ready():
        response = admin_client.post(VIDEOS, {'animation': animation.pk, 'video_settings': settings}, format='json')
    assert response.status_code == 400 and 'video_settings' in response.data
    assert not AnimationVideo.objects.exists()

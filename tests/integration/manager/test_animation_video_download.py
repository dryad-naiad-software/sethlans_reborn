# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests of ``GET /api/animation-videos/<id>/download/`` and the
routes around it (video-output spec VO-VID-6, VO-VID-7; #398; review items).

* A ``DONE`` video downloads as an attachment with its container's type.
* 404 unless ``DONE`` with its file; #398: a missing file, a folder, a name
  outside ``MEDIA_ROOT``, or a link or junction to a sibling folder sharing
  the media folder's name prefix is a 404, never a 500.
* An unknown video id is a 404 ``{"error": ...}`` on download, retry and
  delete, like every other refusal of these routes.
* A worker's token gets 403; anonymous requests are refused.
* The old ``retry-video`` / ``download-video`` routes are gone; no PUT or PATCH.
"""

import os

import pytest
from rest_framework.test import APIClient

from workers.models import AnimationVideo
from workers.services import animation_video_writes as writes

from .animation_video_helpers import VIDEOS, make_animation, make_video, store_video

pytestmark = pytest.mark.django_db

NEW = {'preset': 'custom', 'container': 'webm', 'codec': 'libvpx-vp9', 'crf': 31, 'framerate': 30}
NO_VIDEO = {'error': 'No video available for download.'}


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    root = tmp_path / 'media'
    root.mkdir()
    settings.MEDIA_ROOT = str(root)
    return root


@pytest.fixture
def start(mocker):
    return mocker.patch('workers.video_assembler.start_build')


class TestDownload:

    def test_vo_vid_6_a_done_video_downloads_as_an_attachment(self, admin_client, project, asset, media):
        animation = make_animation(project, asset)
        video = make_video(animation, 'DONE')
        store_video(media, animation, video, b'the video')
        response = admin_client.get(f'{VIDEOS}{video.pk}/download/')
        assert response.status_code == 200
        assert b''.join(response.streaming_content) == b'the video'
        assert response['Content-Type'] == 'video/mp4'
        assert response['Content-Disposition'] == f'attachment; filename="video-anim_v{video.pk}.mp4"'
        listed = admin_client.get(f'{VIDEOS}?animation={animation.pk}').data
        assert [row['download_url'] for row in listed] == [f'/api/animation-videos/{video.pk}/download/']

    @pytest.mark.parametrize('case', ['assembling', 'no_file', 'missing_398', 'folder_398', 'outside_398'])
    def test_vo_vid_6_and_398_no_video_is_a_404(self, admin_client, project, asset, media, case):
        animation = make_animation(project, asset)
        video = make_video(animation, 'ASSEMBLING' if case == 'assembling' else 'DONE')
        if case in ('assembling', 'folder_398'):
            name = store_video(media, animation, video)
            if case == 'folder_398':
                os.remove(media / name)
                (media / name).mkdir()
        elif case == 'missing_398':
            AnimationVideo.objects.filter(pk=video.pk).update(file='assets/gone/video.mp4')
        elif case == 'outside_398':
            (media.parent / 'media2').mkdir()
            (media.parent / 'media2' / 'v.mp4').write_bytes(b'not yours')
            AnimationVideo.objects.filter(pk=video.pk).update(file='../media2/v.mp4')
        response = admin_client.get(f'{VIDEOS}{video.pk}/download/')
        assert (response.status_code, response.data) == (404, NO_VIDEO)

    def test_398_a_link_to_a_sibling_folder_sharing_the_prefix_is_a_404(self, admin_client, project, asset, media):
        """``startswith(MEDIA_ROOT)`` let ``<media>2/...`` through; ``commonpath`` does not.

        A symbolic link to the file, else (Windows without link rights) a
        junction to the sibling folder.
        """
        video = make_video(make_animation(project, asset), 'DONE')
        sibling = media.parent / 'media2'
        sibling.mkdir()
        (sibling / 'v.mp4').write_bytes(b'not yours')
        junction = None
        try:
            os.symlink(sibling / 'v.mp4', media / 'link.mp4')
            name = 'link.mp4'
        except OSError:
            if os.name != 'nt':
                pytest.skip('no rights to make a symbolic link')
            import _winapi
            junction = media / 'j'
            _winapi.CreateJunction(str(sibling), str(junction))
            name = 'j/v.mp4'
        try:
            AnimationVideo.objects.filter(pk=video.pk).update(file=name)
            response = admin_client.get(f'{VIDEOS}{video.pk}/download/')
            assert (response.status_code, response.data) == (404, NO_VIDEO)
        finally:
            if junction is not None:
                os.rmdir(junction)  # the junction only; the sibling keeps its file
        assert (sibling / 'v.mp4').read_bytes() == b'not yours'


@pytest.mark.parametrize('method, suffix, body', [
    ('get', 'download/', NO_VIDEO),
    ('post', 'retry/', {'error': writes.VIDEO_GONE}),
    ('delete', '', {'error': writes.VIDEO_GONE}),
], ids=['download', 'retry', 'delete'])
def test_django_review_an_unknown_video_is_a_404_error_body(admin_client, method, suffix, body):
    response = getattr(admin_client, method)(f'{VIDEOS}999999/{suffix}')
    assert (response.status_code, response.data) == (404, body)


@pytest.mark.parametrize('method, suffix', [
    ('get', ''), ('post', ''), ('get', '1/download/'), ('post', '1/retry/'), ('delete', '1/'),
], ids=['list', 'create', 'download', 'retry', 'delete'])
def test_security_review_a_worker_token_is_refused(make_worker_client, project, asset, start, method, suffix):
    video = make_video(make_animation(project, asset), 'ERROR')
    _worker, client, _token = make_worker_client('render-node')
    url = f'{VIDEOS}{suffix}'.replace('/1/', f'/{video.pk}/')
    body = {'animation': video.animation_id, 'video_settings': NEW} if suffix == '' and method == 'post' else None
    response = getattr(client, method)(url, body, format='json')
    assert response.status_code == 403
    video.refresh_from_db()
    assert video.status == 'ERROR' and AnimationVideo.objects.count() == 1


def test_vo_vid_5_anonymous_is_refused(project, asset, start):
    animation = make_animation(project, asset)
    response = APIClient().post(VIDEOS, {'animation': animation.pk, 'video_settings': NEW}, format='json')
    assert response.status_code in (401, 403) and not AnimationVideo.objects.exists()


@pytest.mark.parametrize('route', ['retry-video', 'download-video'])
def test_vo_vid_7_the_old_animation_video_routes_are_gone(admin_client, project, asset, route):
    animation = make_animation(project, asset)
    method = admin_client.post if route == 'retry-video' else admin_client.get
    assert method(f'/api/animations/{animation.pk}/{route}/').status_code == 404


def test_vo_vid_6_no_put_or_patch(admin_client, project, asset):
    video = make_video(make_animation(project, asset), 'DONE')
    assert admin_client.patch(f'{VIDEOS}{video.pk}/', {'status': 'ERROR'}, format='json').status_code == 405
    assert admin_client.put(f'{VIDEOS}{video.pk}/', {'status': 'ERROR'}, format='json').status_code == 405

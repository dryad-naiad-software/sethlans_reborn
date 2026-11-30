# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests of an animation's first video (video-output VO-VID-3,
VO-VID-4) and its settings checks.

Covers: ``video_settings`` on animation create makes one ``PENDING``
``AnimationVideo`` with the expanded settings and is never read back;
invalid settings are refused; an update carrying ``video_settings`` is
refused with ``video_settings_immutable`` and names
``/api/animation-videos/``; the create-time FFmpeg guard; a tiled
animation's last frame saved DONE claims its video.
"""

import pytest

from workers.models import Animation, AnimationFrame, AnimationFrameStatus, AnimationVideo
from workers.services.parts_check import registry as parts_registry
from workers.serializers.video_settings_validation import VIDEO_SETTINGS_IMMUTABLE

from .animation_video_helpers import SETTINGS

ANIMATIONS = '/api/animations/'


@pytest.fixture
def animation_payload(project, asset):
    """Base payload for creating an animation."""
    return {
        'name': 'TestVideoAnim', 'project': project.pk, 'asset_id': asset.pk,
        'output_file_pattern': 'frame_####.png', 'start_frame': 1, 'end_frame': 3, 'frame_step': 1,
        'render_settings': {'render.image_settings.file_format': 'PNG'},
    }


@pytest.fixture
def ffmpeg_state():
    """Seed the parts-check FFmpeg state; the prior state is restored after the test."""
    prior = parts_registry.get_status("ffmpeg")

    def seed(status, error=None):
        parts_registry._publish("ffmpeg", parts_registry.Status(status=status, error=error))
    seed('ready')
    yield seed
    parts_registry._publish("ffmpeg", prior)


def _post(admin_client, body):
    return admin_client.post(ANIMATIONS, body, format='json')


class TestFirstVideo:
    """VO-VID-3: the create's ``video_settings`` becomes the animation's first video."""

    def test_create_with_a_preset_makes_one_pending_video_with_the_expanded_settings(
            self, admin_client, animation_payload, ffmpeg_state):
        animation_payload['video_settings'] = {'preset': 'web_h264', 'framerate': 24}
        response = _post(admin_client, animation_payload)
        assert response.status_code == 201, response.data
        assert 'video_settings' not in response.data
        [video] = response.data['videos']
        assert (video['status'], video['settings'], video['download_url']) == ('PENDING', SETTINGS, None)
        assert AnimationVideo.objects.get(pk=video['id']).animation_id == response.data['id']

    @pytest.mark.parametrize('body', [{}, {'video_settings': None}], ids=['absent', 'null'])
    def test_create_without_video_settings_makes_no_video(self, admin_client, animation_payload, ffmpeg_state, body):
        response = _post(admin_client, {**animation_payload, **body})
        assert response.status_code == 201 and response.data['videos'] == []
        assert not AnimationVideo.objects.exists()

    @pytest.mark.parametrize('settings, text', [
        ({'preset': 'nonexistent', 'framerate': 24}, 'Unknown video preset'),
        ({'preset': 'web_h264', 'framerate': 0}, 'Framerate'),
        ({'preset': 'custom', 'container': 'mp4', 'codec': 'libvpx-vp9', 'framerate': 24, 'crf': 31}, 'not valid for'),
        ({'preset': 'web_h264', 'framerate': 24, 'exr': True}, 'not available for OPEN_EXR'),
    ], ids=['unknown-preset', 'framerate', 'codec-container', 'hdr'])
    def test_invalid_settings_are_refused_and_nothing_is_created(
            self, admin_client, animation_payload, ffmpeg_state, settings, text):
        if settings.pop('exr', False):
            animation_payload['render_settings'] = {'render.image_settings.file_format': 'OPEN_EXR'}
            animation_payload['output_file_pattern'] = 'frame_####.exr'
        animation_payload['video_settings'] = settings
        response = _post(admin_client, animation_payload)
        assert response.status_code == 400 and text in str(response.data)
        assert not Animation.objects.exists() and not AnimationVideo.objects.exists()


class TestUpdateRefusesVideoSettings:
    """VO-VID-3: a PATCH never carries video settings, not even unchanged or null ones."""

    @pytest.mark.parametrize('sent', [
        {'preset': 'web_h264', 'framerate': 24}, {'preset': 'hq_h265', 'framerate': 30}, None,
    ], ids=['same', 'other', 'null'])
    def test_patch_with_video_settings_is_refused_naming_the_videos_endpoint(
            self, admin_client, animation_payload, ffmpeg_state, sent):
        animation_payload['video_settings'] = {'preset': 'web_h264', 'framerate': 24}
        anim_id = _post(admin_client, animation_payload).data['id']
        response = admin_client.patch(f'{ANIMATIONS}{anim_id}/', {'video_settings': sent}, format='json')
        assert response.status_code == 400
        leaf = response.data['video_settings'][0]
        assert (str(leaf), leaf.code) == (VIDEO_SETTINGS_IMMUTABLE, 'video_settings_immutable')
        assert '/api/animation-videos/' in str(leaf)
        assert list(AnimationVideo.objects.values_list('status', 'settings')) == [('PENDING', SETTINGS)]

    def test_patch_without_video_settings_writes_no_video_row(self, admin_client, animation_payload, ffmpeg_state):
        animation_payload['video_settings'] = {'preset': 'web_h264', 'framerate': 24}
        anim_id = _post(admin_client, animation_payload).data['id']
        AnimationVideo.objects.filter(animation_id=anim_id).update(status='DONE', file='kept.mp4')
        response = admin_client.patch(f'{ANIMATIONS}{anim_id}/', {'name': 'Renamed Anim'}, format='json')
        assert response.status_code == 200, response.data
        assert [(video['status'], video['file'].rsplit('/', 1)[-1]) for video in response.data['videos']] == [
            ('DONE', 'kept.mp4')]


class TestSystemInfoEndpoint:
    """``GET /api/system-info/`` was removed (``/api/ffmpeg-status/`` replaced it)."""

    def test_url_is_removed(self, admin_client):
        assert admin_client.get('/api/system-info/').status_code == 404


class TestVideoAssemblyAvailabilityGuard:
    """A create with ``video_settings`` while FFmpeg is not ready is a standard DRF 400
    with the closed-vocab code ``video_assembly_unavailable``; one without is unaffected."""

    @pytest.mark.parametrize('state', ['installing', 'failed'])
    def test_create_with_video_settings_while_not_ready_returns_400(
            self, admin_client, animation_payload, ffmpeg_state, state):
        ffmpeg_state(state, error='checksum_mismatch' if state == 'failed' else None)
        animation_payload['video_settings'] = {'preset': 'web_h264', 'framerate': 24}
        response = _post(admin_client, animation_payload)
        assert response.status_code == 400
        assert response.data['video_settings'] == ['video_assembly_unavailable']
        assert response.data['video_settings'][0].code == 'video_assembly_unavailable'
        assert 'error' not in response.data

    @pytest.mark.parametrize('body', [{}, {'video_settings': None}], ids=['absent', 'null'])
    def test_create_without_video_settings_while_not_ready_succeeds(
            self, admin_client, animation_payload, ffmpeg_state, body):
        ffmpeg_state('installing')
        response = _post(admin_client, {**animation_payload, **body})
        assert response.status_code == 201 and response.data['videos'] == []


class TestTiledAnimationVideoTrigger:
    """VO-VID-4: the last AnimationFrame saved DONE (``frame.save()`` fires post_save)
    claims the tiled animation's PENDING video and starts one build."""

    def test_frame_save_claims_the_pending_video(self, db, project, asset, mocker, django_capture_on_commit_callbacks):
        start = mocker.patch('workers.video_assembler.start_build')
        anim = Animation.objects.create(
            name='TiledTrigger', project=project, asset=asset, output_file_pattern='frame_####.png',
            start_frame=1, end_frame=2, frame_step=1, tiling_config='2x2',
            render_settings={'render.image_settings.file_format': 'PNG'},
        )
        video = AnimationVideo.objects.create(animation=anim, settings=SETTINGS)
        f1 = AnimationFrame.objects.create(animation=anim, frame_number=1)
        f2 = AnimationFrame.objects.create(animation=anim, frame_number=2)

        with django_capture_on_commit_callbacks(execute=True):
            f1.status = AnimationFrameStatus.DONE
            f1.save(update_fields=['status'])
        video.refresh_from_db()
        assert video.status == 'PENDING'

        with django_capture_on_commit_callbacks(execute=True):
            f2.status = AnimationFrameStatus.DONE
            f2.save(update_fields=['status'])
        video.refresh_from_db()
        assert video.status == 'ASSEMBLING'
        start.assert_called_once_with(video.pk)

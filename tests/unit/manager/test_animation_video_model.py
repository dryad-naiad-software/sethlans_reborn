# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests of the ``AnimationVideo`` model and its stored name, without a
database (video-output spec VO-VID-1, VO-VID-10).
"""

import uuid
from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError
from django.db import models

from workers.models import Animation, AnimationVideo
from workers.models.upload_paths import animation_video_name

SETTINGS = {'preset': 'web_h264', 'container': 'mp4', 'codec': 'libx264', 'crf': 23, 'framerate': 24}


class TestModel:

    def test_vo_vid_1_fields(self):
        field = AnimationVideo._meta.get_field('animation')
        assert (field.related_model, field.remote_field.on_delete, field.remote_field.related_name) == (
            Animation, models.CASCADE, 'videos')
        assert AnimationVideo._meta.get_field('status').default == 'PENDING'
        assert AnimationVideo._meta.get_field('file').max_length == 512
        assert AnimationVideo._meta.ordering == ['animation', 'id']
        assert not {'video_settings', 'video_status', 'video_file', 'video_error'} & {
            f.name for f in Animation._meta.get_fields()}  # VO-VID-2

    def test_vo_vid_1_clean_accepts_complete_settings(self):
        AnimationVideo(settings=dict(SETTINGS)).clean()

    @pytest.mark.parametrize('settings, text', [
        (['web_h264'], 'must be a JSON object'),
        ({'preset': 'web_h264', 'framerate': 24}, 'Missing required keys: codec, container, crf'),
    ], ids=['not-a-dict', 'missing-keys'])
    def test_vo_vid_1_clean_refuses_a_bad_schema(self, settings, text):
        with pytest.raises(ValidationError) as caught:
            AnimationVideo(settings=settings).clean()
        assert text in str(caught.value.message_dict['video_settings'])


class TestStoredName:

    PROJECT = uuid.UUID('0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0')

    @pytest.mark.parametrize('name, slug', [('My Anim', 'my-anim'), ('!!!!', 'animation')], ids=['slug', 'fallback'])
    def test_vo_vid_10_name_under_the_full_project_uuid_and_the_video_id(self, name, slug):
        animation = SimpleNamespace(name=name, pk=7, project_id=self.PROJECT)
        assert animation_video_name(animation, 12, 'webm') == (
            f'assets/{self.PROJECT}/outputs/{slug}-7/videos/12/{slug}.webm')

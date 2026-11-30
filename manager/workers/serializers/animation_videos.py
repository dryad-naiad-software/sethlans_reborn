# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Serializers of animation videos (video-output spec VO-VID-1, VO-VID-3, VO-VID-5).

* :class:`AnimationVideoSerializer` is the read shape of one video, used
  by ``/api/animation-videos/`` and nested (read-only) in an animation's
  ``videos`` list.  ``download_url`` is set only for a ``DONE`` video.
* :class:`AnimationVideoCreateSerializer` reads the body of
  ``POST /api/animation-videos/``; the settings themselves are checked by
  :func:`validated_video_settings` under the Animation row lock
  (``services.animation_video_writes``), after the 404 and 409 checks.
* :func:`validated_video_settings` is the one settings check of both ways
  a video is made (animation create and "make another video"): FFmpeg
  ready, the output format, preset or custom codec/container/crf, the
  frame rate (VO-RATE-1) and ``AnimationVideo.clean()``.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.urls import reverse
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from ..constants_video import VideoStatus
from ..models import AnimationVideo
from .video_settings_validation import expand_and_validate_video_settings, validate_video_settings_create_guard


def validated_video_settings(value, file_format):
    """The expanded settings of a new video, or ``ValidationError`` keyed ``video_settings``."""
    try:
        validate_video_settings_create_guard(value)
    except serializers.ValidationError as exc:
        raise serializers.ValidationError({'video_settings': exc.detail}) from None
    settings = expand_and_validate_video_settings(value, file_format)
    try:
        AnimationVideo(settings=settings).clean()
    except DjangoValidationError as exc:
        raise serializers.ValidationError(exc.message_dict) from None
    return settings


class AnimationVideoSerializer(serializers.ModelSerializer):
    """One video of an animation (read only)."""

    download_url = serializers.SerializerMethodField(
        help_text="The video's download link while it is DONE, else null.",
    )

    class Meta:
        model = AnimationVideo
        fields = [
            'id', 'animation', 'settings', 'status', 'error', 'file',
            'created_at', 'completed_at', 'download_url',
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_download_url(self, obj):
        if obj.status != VideoStatus.DONE or not obj.file:
            return None
        return reverse('animation-video-download', kwargs={'pk': obj.pk})


class AnimationVideoCreateSerializer(serializers.Serializer):
    """The body of ``POST /api/animation-videos/`` ("make another video")."""

    animation = serializers.IntegerField(min_value=1, help_text="The DONE animation to make the video from.")
    video_settings = serializers.JSONField(
        help_text="As at animation create: preset (or custom container, codec, crf) and framerate.",
    )

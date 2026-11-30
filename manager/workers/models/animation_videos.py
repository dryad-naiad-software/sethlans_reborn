# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One video of an animation (video-output spec VO-VID-1).

An animation can have any number of videos, each made from its finished
frames with its own settings.  The video made at animation create starts
``PENDING`` and is claimed when the animation turns DONE; one made later
("make another video") or retried starts ``ASSEMBLING`` at once.

Lock rule: every writer of these rows first locks the animation row with
``parent_status.lock_parent(Animation, animation_id)`` in its transaction,
then reads or writes the video row, so at most one video per animation is
``PENDING`` or ``ASSEMBLING``.  Status writes are ``QuerySet.update()``.
"""

from django.core.exceptions import ValidationError
from django.db import models

from ..constants_video import VideoStatus
from .animations import Animation

VIDEO_SETTINGS_REQUIRED_KEYS = frozenset({'preset', 'container', 'codec', 'framerate', 'crf'})


class AnimationVideo(models.Model):
    """A video built from an animation's frames."""

    animation = models.ForeignKey(Animation, on_delete=models.CASCADE, related_name='videos')
    settings = models.JSONField(
        help_text="The expanded video settings: preset, container, codec, crf, framerate.",
    )
    status = models.CharField(max_length=20, choices=VideoStatus.choices, default=VideoStatus.PENDING)
    # The name is always set by the build (VO-VID-10, ``animation_video_name``), never by an upload.
    file = models.FileField(max_length=512, blank=True, default='')
    error = models.TextField(blank=True, default='', help_text="Why the last build failed.")
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['animation', 'id']

    def clean(self):
        """The settings schema: a JSON object holding every required key."""
        if not isinstance(self.settings, dict):
            raise ValidationError({'video_settings': 'video_settings must be a JSON object.'})
        missing = VIDEO_SETTINGS_REQUIRED_KEYS - set(self.settings)
        if missing:
            raise ValidationError({'video_settings': f"Missing required keys: {', '.join(sorted(missing))}"})

    def __str__(self):
        return f'{self.animation_id} video {self.pk}'

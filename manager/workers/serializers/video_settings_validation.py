# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Shared video_settings validation logic for animation videos.

Split out of ``animations.py`` to keep that file under the 300-line cap.
Public callables are used by ``animation_videos.validated_video_settings``
(animation create and ``POST /api/animation-videos/``) and by
``animations.AnimationSerializer``:

- ``validate_video_settings_create_guard`` — defensive create-time guard
  that rejects video_settings while FFmpeg is not yet ready
  (spec FR §128-133, ``code="video_assembly_unavailable"``).
- ``expand_and_validate_video_settings`` — preset expansion + format
  compatibility + framerate range checks; mutates and returns the dict.
- ``raise_video_settings_immutable`` — builds the closed-vocab DRF error
  refusing ``video_settings`` on an animation update (video-output
  VO-VID-3; ``code="video_settings_immutable"`` propagated to the leaf
  ``ErrorDetail``, whose text names ``/api/animation-videos/``).
"""

from rest_framework import serializers

from ..constants_video import (
    NTSC_RATES, VIDEO_PRESETS, VIDEO_CODECS, VIDEO_CONTAINERS,
    VIDEO_CODEC_CONTAINER_MAP, VIDEO_COMPATIBLE_FORMATS,
)


def validate_video_settings_create_guard(value):
    """Reject video_settings creates while FFmpeg is not ready.

    Defensive guard for the boot-window race where an admin
    submits an animation with ``video_settings`` before the
    manager's parts-check has finished resolving FFmpeg.  Per
    spec FR §128-133, the rejection is a standard DRF 400 with
    ``code="video_assembly_unavailable"`` (not a custom error
    envelope), and a non-null ``video_settings`` is the only
    case that triggers it.

    Race-window note (LOW concurrency, per spec FR §133):
    there is a microscopic window between this status read and
    the model save where the parts-check could flip
    ``installing -> ready``.  Worst case is a spurious 400
    during the boot-overlap window; the user retries.  Failing
    closed is the safe direction — synchronization is not added.
    """
    if value is not None:
        from ..services import parts_check
        snapshot = parts_check.get_status("ffmpeg")
        if snapshot.status != "ready":
            raise serializers.ValidationError(
                "video_assembly_unavailable",
                code="video_assembly_unavailable",
            )
    return value


def expand_and_validate_video_settings(video_settings, file_format, require_framerate=True):
    """Validate and expand video_settings, returning the final dict.

    ``require_framerate=False`` (Unreal sequences, D19): the rate comes
    from the sequence, so a sent ``framerate`` is refused.
    """
    if not isinstance(video_settings, dict):
        raise serializers.ValidationError(
            {"video_settings": "Must be a JSON object."}
        )
    if not require_framerate and 'framerate' in video_settings:
        raise serializers.ValidationError(
            {"video_settings": "Do not send framerate: the video uses the sequence's display rate."}
        )

    # Check HDR format restriction
    if file_format not in VIDEO_COMPATIBLE_FORMATS:
        raise serializers.ValidationError(
            {"video_settings": (
                f"Video output is not available for {file_format} format. "
                f"Use PNG, JPEG, TIFF, BMP, or Targa."
            )}
        )

    preset = video_settings.get('preset')
    if preset is None:
        raise serializers.ValidationError(
            {"video_settings": "The 'preset' key is required."}
        )
    # Each name is checked as text before any lookup: a list or object is a 400, not a TypeError.
    if not isinstance(preset, str):
        raise serializers.ValidationError({"video_settings": "The 'preset' must be text."})

    if preset != 'custom':
        _expand_preset(video_settings, preset)
    else:
        _validate_custom_settings(video_settings)
    if not require_framerate:
        return video_settings

    # Validate framerate (required for both modes)
    if not is_allowed_framerate(video_settings.get('framerate')):
        raise serializers.ValidationError({"video_settings": FRAMERATE_MESSAGE})

    return video_settings


FRAMERATE_MESSAGE = (
    "Framerate must be a whole number from 1 to 120, "
    "or [24000, 1001], [30000, 1001] or [60000, 1001]."
)


def is_allowed_framerate(framerate):
    """VO-RATE-1: an exact int 1-120 (``True`` is not one), or one of the
    ``NTSC_RATES`` pairs as a two-item list of exact ints."""
    if type(framerate) is int:
        return 1 <= framerate <= 120
    if type(framerate) is list and len(framerate) == 2 and all(type(item) is int for item in framerate):
        return tuple(framerate) in NTSC_RATES
    return False


def _expand_preset(video_settings, preset):
    """Look up a preset and merge its values into video_settings."""
    if preset not in VIDEO_PRESETS:
        raise serializers.ValidationError(
            {"video_settings": f"Unknown video preset '{preset}'."}
        )
    preset_config = VIDEO_PRESETS[preset]
    video_settings['container'] = preset_config['container']
    video_settings['codec'] = preset_config['codec']
    video_settings['crf'] = preset_config['crf']


def _validate_custom_settings(video_settings):
    """Validate custom mode container, codec, and crf values."""
    container = video_settings.get('container')
    codec = video_settings.get('codec')
    if not isinstance(container, str) or container not in VIDEO_CONTAINERS:
        raise serializers.ValidationError(
            {"video_settings": f"Invalid container '{container}'."}
        )
    if not isinstance(codec, str) or codec not in VIDEO_CODECS:
        raise serializers.ValidationError(
            {"video_settings": f"Invalid codec '{codec}'."}
        )
    valid_containers = VIDEO_CODEC_CONTAINER_MAP.get(codec, [])
    if container not in valid_containers:
        raise serializers.ValidationError(
            {"video_settings": (
                f"Codec '{codec}' is not valid for "
                f"container '{container}'."
            )}
        )
    crf = video_settings.get('crf')
    if not isinstance(crf, int) or not (0 <= crf <= 51):
        raise serializers.ValidationError(
            {"video_settings": "CRF must be an integer between 0 and 51."}
        )


VIDEO_SETTINGS_IMMUTABLE = (
    "An animation's video settings cannot be changed; make another video "
    "with POST /api/animation-videos/."
)


def raise_video_settings_immutable():
    """Raise the closed-vocab DRF error refusing ``video_settings`` on an update (VO-VID-3).

    ``serializers.ValidationError(detail=dict, code=...)`` silently drops
    the ``code`` kwarg (DRF wraps the leaves with
    ``ErrorDetail(... code='invalid')``).  The frontend shows the leaf
    text, but any API consumer (mobile, CLI, integration tests) that
    introspects
    ``response.data['video_settings'][0].code`` needs the code propagated
    to the leaf — so we construct the ``ErrorDetail`` ourselves with the
    closed-vocab code attached.
    """
    raise serializers.ValidationError({
        "video_settings": [
            serializers.ErrorDetail(
                VIDEO_SETTINGS_IMMUTABLE,
                code="video_settings_immutable",
            ),
        ],
    })

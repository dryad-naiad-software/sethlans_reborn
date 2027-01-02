# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Shared render_settings validation logic used by multiple serializers.
"""

import os
import re

from rest_framework import serializers

from .. import tiling
from ..job_cap import check_job_cap
from ..constants import (
    DEFAULT_OUTPUT_FORMAT,
    FORMAT_COLOR_DEPTHS,
    FORMAT_EXTENSIONS,
    CyclesFeatureSet,
    OutputFormat,
    RenderSettings,
)
from ..tile_limits import check_tile_limits

# The first Blender release whose Cycles settings have no ``feature_set``
# (#244; measured: present on 4.1, 4.2 and 4.5, absent on 5.0 and 5.2).
CYCLES_FEATURE_SET_REMOVED_IN = (5, 0)

# Fields whose change on an update can make the feature set / version pair invalid.
_FEATURE_SET_FIELDS = frozenset({'cycles_feature_set', 'blender_version', 'asset'})

# 'major.minor' with an optional patch: '5.0', '5.0.1', '4.5.16'.
_BLENDER_VERSION_RE = re.compile(r'^\s*(\d+)\.(\d+)(?:\.\d+)?\s*$')

# Every color depth some format accepts: '8', '16', '32'.
COLOR_DEPTH_VALUES = tuple(sorted(
    {depth for depths in FORMAT_COLOR_DEPTHS.values() for depth in depths}, key=int,
))

# Image-settings keys that may be left out but never sent as null (#243).
NON_NULL_IMAGE_KEYS = (
    RenderSettings.IMAGE_FILE_FORMAT,
    RenderSettings.IMAGE_QUALITY,
    RenderSettings.IMAGE_COLOR_DEPTH,
)


def validate_tiled_render(res_x, res_y, render_settings, tile_counts):
    """Reject, on create, a tiled render whose tiles cannot be placed (#392).

    The tile edges need the resolution; the effective size (percentage
    honoured) must be within Blender's maximum and split into tiles of at
    least one pixel, and the manager must be able to join them
    (``tile_limits``).  Raised from ``validate()``, so the 400 body is
    ``{"non_field_errors": [...]}``.
    """
    check_job_cap(tile_counts[0] * tile_counts[1])  # UR-DO-5
    if res_x is None or res_y is None:
        raise serializers.ValidationError(tiling.MISSING_TILED_RESOLUTION)
    try:
        size = tiling.check_tiled_render(res_x, res_y, render_settings, *tile_counts)
        named = render_settings or {}
        check_tile_limits(
            size, tile_counts, named.get(RenderSettings.IMAGE_FILE_FORMAT, 'PNG'),
            named.get(RenderSettings.IMAGE_COLOR_DEPTH), named.get(RenderSettings.IMAGE_COLOR_MODE),
        )
    except ValueError as exc:
        raise serializers.ValidationError(str(exc))


def _quoted(values):
    """``('8', '16')`` -> ``"'8', '16'"`` for error messages."""
    return ', '.join(f"'{value}'" for value in values)


def validate_render_settings(render_settings):
    """
    Field-level validator for the ``render_settings`` JSON dict.

    Rules:
    - ``render.image_settings.file_format``, ``.quality`` and ``.color_depth``
      must not be present with a null value (#243): the worker would assign
      ``None`` and Blender rejects it. Leaving a key out uses the default.
    - ``render.image_settings.file_format`` must be a valid OutputFormat value.
    - ``render.image_settings.quality`` must be an int between 1 and 100.
    - ``render.image_settings.color_depth`` must be a string the job's file
      format accepts (``FORMAT_COLOR_DEPTHS``, #243); see
      ``_validate_color_depth``.

    Every serializer that accepts ``render_settings`` (jobs, tiled jobs,
    animations; create and update) runs this as its field validator. An
    update replaces the whole dict, so the dict checked here is the one
    that will be stored.

    Returns the validated render_settings dict, or raises ValidationError.
    """
    if render_settings is not None and not isinstance(render_settings, dict):
        raise serializers.ValidationError("The render settings must be an object.")
    if not render_settings:
        return render_settings

    _reject_null_image_keys(render_settings)

    file_format = render_settings.get(RenderSettings.IMAGE_FILE_FORMAT)
    if file_format is not None:
        if file_format not in OutputFormat.values:
            raise serializers.ValidationError(
                f"Invalid output format '{file_format}'. "
                f"Supported formats: {list(OutputFormat.values)}"
            )

    quality = render_settings.get(RenderSettings.IMAGE_QUALITY)
    if quality is not None:
        if not isinstance(quality, int) or not (1 <= quality <= 100):
            raise serializers.ValidationError(
                "JPEG quality must be an integer between 1 and 100."
            )

    _validate_color_depth(render_settings)
    _validate_frame_rate(render_settings)
    return render_settings


# Blender's hard limits of ``RenderSettings.fps`` and ``.fps_base`` (5.2.2, bl_rna probe; VO-RATE-4).
FPS_RANGE = (1, 32767)
FPS_BASE_RANGE = (0.00001, 1000000)


def _validate_frame_rate(render_settings):
    """``render.fps``: an exact int 1-32767; ``render.fps_base``: an int or float (not bool), 0.00001-1000000."""
    fps = render_settings.get(RenderSettings.FPS)
    if RenderSettings.FPS in render_settings and not (
            type(fps) is int and FPS_RANGE[0] <= fps <= FPS_RANGE[1]):
        raise serializers.ValidationError(
            f"'{RenderSettings.FPS}' must be a whole number from {FPS_RANGE[0]} to {FPS_RANGE[1]}."
        )
    base = render_settings.get(RenderSettings.FPS_BASE)
    if RenderSettings.FPS_BASE in render_settings and not (
            type(base) in (int, float) and FPS_BASE_RANGE[0] <= base <= FPS_BASE_RANGE[1]):
        raise serializers.ValidationError(
            f"'{RenderSettings.FPS_BASE}' must be a number from 0.00001 to 1000000."
        )


def _reject_null_image_keys(render_settings):
    """Reject an image-settings key that is present with a null value."""
    for key in NON_NULL_IMAGE_KEYS:
        if key in render_settings and render_settings[key] is None:
            raise serializers.ValidationError(
                f"'{key}' must not be null; leave the key out to use the default."
            )


def _validate_color_depth(render_settings):
    """
    Reject a ``color_depth`` that Blender does not accept for the job's format.

    The depth must be one of the strings in ``COLOR_DEPTH_VALUES`` (the form
    Blender's enum takes; integers are refused). Without a file format the
    job renders in ``DEFAULT_OUTPUT_FORMAT``, so the depth is checked against
    that. A format with no entry in ``FORMAT_COLOR_DEPTHS`` gets no
    format-specific depth rule.

    Private: it assumes ``validate_render_settings`` has already rejected
    null keys and an unknown or non-string file format.
    """
    color_depth = render_settings.get(RenderSettings.IMAGE_COLOR_DEPTH)
    if color_depth is None:
        return
    if color_depth not in COLOR_DEPTH_VALUES:
        raise serializers.ValidationError(
            f"Color depth must be one of {_quoted(COLOR_DEPTH_VALUES)} (a string)."
        )

    file_format = render_settings.get(RenderSettings.IMAGE_FILE_FORMAT)
    note = ""
    if file_format is None:
        file_format = DEFAULT_OUTPUT_FORMAT
        note = " (the default when no file format is set)"
    allowed = FORMAT_COLOR_DEPTHS.get(file_format)
    if allowed is None or color_depth in allowed:
        return
    raise serializers.ValidationError(
        f"Color depth '{color_depth}' is not supported for output format "
        f"'{file_format}'{note}. Allowed color depths for '{file_format}': "
        f"{_quoted(allowed)}."
    )


def validate_output_pattern_extension(data):
    """
    Validate that ``output_file_pattern`` extension matches the format
    specified in ``render_settings``.

    Only applies when both ``output_file_pattern`` and a file format are
    present in the data.
    """
    render_settings = data.get('render_settings') or {}
    output_pattern = data.get('output_file_pattern')

    if not output_pattern:
        return

    file_format = render_settings.get(
        RenderSettings.IMAGE_FILE_FORMAT, DEFAULT_OUTPUT_FORMAT
    )
    expected_ext = FORMAT_EXTENSIONS.get(file_format)
    if not expected_ext:
        return

    _, actual_ext = os.path.splitext(output_pattern)
    if actual_ext.lower() != expected_ext.lower():
        raise serializers.ValidationError(
            f"Output file pattern extension '{actual_ext}' does not match "
            f"the selected format '{file_format}' "
            f"(expected '{expected_ext}')."
        )


def blender_version_tuple(version):
    """``(major, minor)`` of a Blender version, or ``None`` when unknown.

    ``version`` is a ``SupportedBlenderVersion`` (its ``series`` is read) or
    a version string such as ``'5.0'``, ``'5.0.1'`` or ``'4.5.16'``.
    """
    text = version if isinstance(version, str) else getattr(version, 'series', None)
    match = _BLENDER_VERSION_RE.match(text) if isinstance(text, str) else None
    return (int(match[1]), int(match[2])) if match else None


def blender_has_cycles_feature_set(version):
    """Whether Blender ``version`` still has ``cycles.feature_set`` (#244).

    An unknown version (``None``, or text that is not a version) counts as
    having it: nothing is refused or left out on a guess.
    """
    parsed = blender_version_tuple(version)
    return parsed is None or parsed < CYCLES_FEATURE_SET_REMOVED_IN


def effective_blender_version(attrs, instance):
    """The version the job renders with: its own override, else its asset's project's."""
    if 'blender_version' in attrs:
        version = attrs['blender_version']
    else:
        version = getattr(instance, 'blender_version', None)
    if version is not None:
        return version
    asset = attrs.get('asset') or getattr(instance, 'asset', None)
    return asset.project.blender_version if asset is not None else None


def validate_cycles_feature_set(attrs, instance=None):
    """
    Reject the experimental Cycles feature set on Blender 5.0 and later (#244).

    The pair checked is the one the job will have after the write
    (``attrs`` over ``instance``), and the version is the one it really
    renders with: its ``blender_version``, else its asset's project's (set
    from the default version when the project was created). An update is
    checked only when it sends ``cycles_feature_set``, ``blender_version``
    or ``asset``, so a worker's status PATCH is never refused.
    ``SUPPORTED`` is valid on every version.

    Used by the Job (Blender strategy), TiledJob and Animation serializers.

    Raises ``ValidationError`` keyed by ``cycles_feature_set``.
    """
    if instance is not None and not _FEATURE_SET_FIELDS & attrs.keys():
        return
    feature_set = attrs.get(
        'cycles_feature_set',
        getattr(instance, 'cycles_feature_set', CyclesFeatureSet.SUPPORTED),
    )
    if feature_set != CyclesFeatureSet.EXPERIMENTAL:
        return
    version = effective_blender_version(attrs, instance)
    if blender_has_cycles_feature_set(version):
        return
    cutoff = '.'.join(str(part) for part in CYCLES_FEATURE_SET_REMOVED_IN)
    raise serializers.ValidationError({'cycles_feature_set': [
        f"The '{CyclesFeatureSet.EXPERIMENTAL.value}' Cycles feature set is not "
        f"available in Blender {cutoff} and later (this job uses Blender "
        f"{getattr(version, 'series', version)}). "
        f"Use '{CyclesFeatureSet.SUPPORTED.value}'."
    ]})

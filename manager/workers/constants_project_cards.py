# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The values of a project's ``current_render`` (#859)."""

from django.db import models


class RenderKind(models.TextChoices):
    """What the render is."""
    ANIMATION = 'animation', 'Animation'
    TILED = 'tiled', 'Tiled image'
    SINGLE = 'single', 'Single image'
    SEQUENCE = 'sequence', 'Unreal sequence'


class RenderState(models.TextChoices):
    """What happens with the render now, or how it ended."""
    RENDERING = 'rendering', 'Rendering'
    WAITING = 'waiting', 'Waiting'
    PAUSED = 'paused', 'Paused'
    ASSEMBLING = 'assembling', 'Being put together'
    FAILED = 'failed', 'Failed'
    CANCELED = 'canceled', 'Canceled'
    DONE = 'done', 'Done'


class RenderUnit(models.TextChoices):
    """What ``done``, ``total`` and ``failed`` count."""
    FRAMES = 'frames', 'Frames'
    TILES = 'tiles', 'Tiles'
    IMAGE = 'image', 'Image'
    SHOTS = 'shots', 'Shots'


UNIT_OF_KIND = {
    RenderKind.ANIMATION: RenderUnit.FRAMES, RenderKind.TILED: RenderUnit.TILES,
    RenderKind.SINGLE: RenderUnit.IMAGE, RenderKind.SEQUENCE: RenderUnit.SHOTS,
}


class RenderVideos(models.TextChoices):
    """How the video of a render stands (#867)."""
    NONE = 'none', 'No video'
    BUILDING = 'building', 'Asked for and not there yet'
    READY = 'ready', 'Ready'
    FAILED = 'failed', 'Failed'


class RenderAction(models.TextChoices):
    """What the caller can do with a render now (#867)."""
    PAUSE = 'pause', 'Pause'
    RESUME = 'resume', 'Resume'
    CANCEL = 'cancel', 'Cancel'
    RETRY = 'retry', 'Render the failed or missing parts again'
    RETRY_ASSEMBLY = 'retry_assembly', 'Join the tiles again'
    DELETE = 'delete', 'Delete'
    DOWNLOAD = 'download', 'Download'
    PRIORITY = 'priority', 'Change the priority'

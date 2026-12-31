# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What people read for one frame or tile of a render (#875): "Frame 12", "Tile 1, 2" or "Frame 12, tile 1, 2".

The numbers of a tile are its row and column, counted from 0, as they stand in the name of its job
(``..._Tile_<y>_<x>``).  A tile's name cannot be changed (#644), a plain frame's can, so a frame is told by its number.
"""

from django.utils.text import Truncator

from .parent_status_rules import CHILD_DETAIL_MAX
from .tile_images import tile_place, tile_position

# The columns of a job that :func:`piece_name` reads.
NAME_FIELDS = ('name', 'start_frame', 'animation_frame_id', 'tiled_job_id')


def frame_name(number):
    return f"Frame {number}"


def _tile_name(job_name, word='Tile'):
    position = tile_position(job_name)
    return job_name if position is None else f"{word} {tile_place(*position)}"


def piece_name(job, within_frame=False):
    """The name of the piece ``job``, a dict of ``NAME_FIELDS``; ``within_frame`` leaves out the frame of a tile."""
    if job['tiled_job_id'] or (job['animation_frame_id'] and within_frame):
        return _tile_name(job['name'])
    frame = frame_name(job['start_frame'])
    return f"{frame}, {_tile_name(job['name'], 'tile')}" if job['animation_frame_id'] else frame


def failure_line(name, message):
    """One line of a running render: which piece failed and why."""
    return f"{name}: {Truncator(message.strip()).chars(CHILD_DETAIL_MAX, truncate='...')}"

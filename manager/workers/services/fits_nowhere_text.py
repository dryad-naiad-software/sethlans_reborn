# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What a stopped job says when its render fits nowhere (Unreal per-machine
memory test FR-MT-N-2): the largest card tried, and whether that was tried
with texture streaming on too (#732).  It names no machine and no card.
"""

from .streaming_retry import decisive_reserve_mb, ran_with_streaming

_START = "This render does not fit on any graphics card that is on. On the largest card tried"
_OPTIONS = ("Options: render at a lower resolution, use draft settings, or add a machine with a larger card "
            "and render again.")
MESSAGE = f"{_START} ({{total}} MB), it used at least {{lower}} MB {{size}} without fitting. {_OPTIONS}"
STREAMING_MESSAGE = (f"{_START} it does not fit, also with texture streaming on: at least {{lower}} MB "
                     f"on a {{total}} MB card {{size}}. {_OPTIONS}")
RESERVE_MESSAGE = (f"{_START} ({{total}} MB), with texture streaming on, it needs about {{lower}} MB, "
                   f"including a {{reserve}} MB reserve, {{size}}. {_OPTIONS}")


def lower_bound(record):
    """The record's lower bound; without one, its result peak."""
    if record.lower_bound_mb is not None:
        return record.lower_bound_mb
    return max(record.peak_mb or 0, record.job_peak_max_mb or 0)


def message(record, size):
    """The error text for the ``record`` of the largest card tried; ``size`` is the output size text."""
    reserve = decisive_reserve_mb(record)
    template = RESERVE_MESSAGE if reserve else STREAMING_MESSAGE if ran_with_streaming(record) else MESSAGE
    return template.format(total=record.gpu_total_mb, lower=lower_bound(record), size=size, reserve=reserve)

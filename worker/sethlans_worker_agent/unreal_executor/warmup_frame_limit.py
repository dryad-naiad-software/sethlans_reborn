# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The frame rate limit of the warm-up (#786).

With ``-RenderOffscreen`` on Linux nothing makes Unreal wait for the graphics
card, and a light scene drawn at the editor's own limit of 120 frames per
second (``EditorEngine.cpp:2540-2551``, ``BaseEngine.ini:2060``) has lost the
graphics device. A lower limit is meant to make that less likely; this is not
yet shown on real hardware. So a system whose record names ``warmup_max_fps`` (Linux)
runs the warm-up with ``t.MaxFPS``; its pictures are thrown away. The visits
of the warm-up are timed by the clock, not by frames, so it takes no longer.
The main thread takes in finished shader maps for about 10 ms per frame, so a
big cold project takes them in at about half the speed; the hold at the end of
the warm-up is meant to cover that.

The warm-up script sets the limit, not the command line: every editor start
applies the project's game user settings, whose own limit (none by default)
replaces a ``t.MaxFPS`` given as ``-DPCVars`` or ``-ForceDPCVars``, because
``UEngine::SetMaxFPS`` keeps the rank of the last setter (UE 5.8.4:
``EditorEngine.cpp:1372-1377``, ``GameUserSettings.cpp:537``,
``UnrealEngine.cpp:12247-12255``). The script runs after that, at the end of
the editor's first frame, before the map is loaded.

The proof is what Unreal itself answers at the end of the warm-up, together
with the frames per second it drew: a project with a fixed frame rate
(``bUseFixedFrameRate``) ignores ``t.MaxFPS``, which still reads as set. A
limit that was not in force is reported and does not fail the job: the
warm-up went well without it. The project's own code can write the result
file, so only a plain number is taken from it.
"""
import logging
import re
from pathlib import Path
from typing import Optional

from sethlans_worker_agent.unreal_executor import queue_prep, system_table

logger = logging.getLogger(__name__)
UNKNOWN = 'unknown'
TOLERANCE = 1.2         # a drawn rate up to this many times the limit kept it
MAX_RATE = 1_000_000    # a higher rate is no measurement
_VALUE = re.compile(r'[0-9.]{1,16}', re.ASCII)


def limit() -> Optional[int]:
    """The frames per second the warm-up may draw on this system; ``None``: no limit is set."""
    return system_table.current().warmup_max_fps


def forget(params: dict, result_path) -> None:
    """Remove the result of an earlier warm-up of the job, so it cannot speak for the next one."""
    if 'max_fps' in params:
        Path(result_path).unlink(missing_ok=True)


def _value(result: dict) -> str:
    """The limit Unreal gave, or ``UNKNOWN``."""
    value = result.get('max_fps')
    return value if isinstance(value, str) and _VALUE.fullmatch(value) else UNKNOWN


def _rate(result: dict):
    """The frames per second drawn, or ``UNKNOWN`` (NaN and infinity fail the comparison)."""
    rate = result.get('frames_per_second')
    number = isinstance(rate, (int, float)) and not isinstance(rate, bool)
    return rate if number and 0 <= rate < MAX_RATE else UNKNOWN


def note(params: dict, result_path, summary) -> None:
    """Report the limit Unreal had at the end of the warm-up, and the frames per second it drew."""
    if 'max_fps' not in params:
        return
    wanted, result = params['max_fps'], queue_prep.load(result_path) or {}
    value, rate = _value(result), _rate(result)
    summary.set('warmup_max_fps', value)
    summary.set('warmup_frames_per_second', rate)
    text = f"The warm-up's limit of {wanted} frames per second"
    if UNKNOWN in (value, rate):
        text = f"{text} could not be confirmed"
    elif value == str(wanted) and rate <= wanted * TOLERANCE:
        logger.info("%s was in force (%s drawn).", text, rate)
        return
    else:
        text = f"{text} was not in force ({rate} drawn)"
    text = f"{text}. The render itself is not affected."
    logger.warning("%s (t.MaxFPS: %s)", text, value)
    summary.warn(text)

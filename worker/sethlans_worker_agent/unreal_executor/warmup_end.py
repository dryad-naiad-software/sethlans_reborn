# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How a warm-up ended (#814, #818).

The warm-up used to hold its last frame for a fixed 240 s. That was too short for a scene whose meshes take longer to
build (the render then built them again, although the warm-up counted), and too long when nothing was left to do. Now
its script asks Unreal to finish everything it prepares (``Editor.AsyncAssetCompilationFinishAll``), draws for
``warmup_hold_seconds`` and asks again, up to five times, until nothing new came up.

Before a shot start is left, Unreal compiles all shaders of what is loaded (#820): the editor compiles only those it
draws, so a render right after a warm-up still compiled about 1,200 of them. When the time gets short the script
leaves out these calls; the warm-up still counts, and the summary has a warning with their number.

A warm-up whose every round found new work still counts, because each round finished all that was known then; without
that, every job of the sequence would warm up again. The job's summary then has a warning with the times. A warm-up
that is still waiting when ``warmup_timeout_seconds`` have passed is ended by the worker and does not count
(``render_check``).

Not covered by Unreal's command (UE 5.8.4): what the graphics driver prepares, textures and levels that are streamed
in, and the Nanite meshes of landscapes (``LandscapeSubsystem.cpp`` builds them outside the asset compilers).

The project's own code can write the result file, so only plain numbers are taken from it.
"""
import logging
from pathlib import Path
from typing import Iterator

from sethlans_worker_agent.unreal_executor import queue_prep

logger = logging.getLogger(__name__)
MAX_TIMES = 5


def forget(result_path) -> None:
    """Remove the result of an earlier warm-up of the job, so it cannot speak for the next one."""
    Path(result_path).unlink(missing_ok=True)


def _times(result: dict) -> str:
    """The seconds of the finishes after drawing (the first one always has work), or ``unknown``."""
    times = result.get('finishes')
    times = times[1:MAX_TIMES + 1] if isinstance(times, list) else []
    if not times or not all(type(t) in (int, float) and 0 <= t < 1e6 for t in times):
        return 'unknown'
    return ', '.join(f"{t:.1f}" for t in times)


def _warnings(result: dict) -> Iterator[str]:
    left_out = result.get('shaders_left_out')
    if type(left_out) is int and 0 < left_out < 1e6:
        yield (f"The warm-up had no time to compile all shaders at {left_out} of its frames; the render may compile some "
               "itself. A higher warmup_timeout_seconds gives it more time.")
    if result.get('quiet') is False:
        yield (f"Unreal still found something new to prepare each time the warm-up asked it to finish "
               f"(seconds: {_times(result)}). The render may have to prepare more itself.")


def note(result_path, summary) -> None:
    """Warn when shaders were left out, and when Unreal had new work to finish after every round of drawing."""
    for text in _warnings(queue_prep.load(result_path) or {}):
        logger.warning("%s", text)
        summary.warn(text)

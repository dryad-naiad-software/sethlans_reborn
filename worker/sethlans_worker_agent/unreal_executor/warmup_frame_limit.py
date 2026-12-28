# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The frame rate limit of the warm-up (#786).

With ``-RenderOffscreen`` on Linux nothing makes Unreal wait for the graphics
card, and a light scene drawn as fast as the processor can has lost the
graphics device. So a system whose record names ``warmup_max_fps`` (Linux)
runs the warm-up with ``t.MaxFPS``; its pictures are thrown away. The visits
of the warm-up are timed by the clock, not by frames, so it takes no longer.

The warm-up script sets the limit, not the command line: every editor start
applies the project's game user settings, whose own limit (none by default)
replaces a ``t.MaxFPS`` given as ``-DPCVars`` or ``-ForceDPCVars``, because
``UEngine::SetMaxFPS`` keeps the rank of the last setter (UE 5.8.4:
``EditorEngine.cpp:1372-1377``, ``GameUserSettings.cpp:537``,
``UnrealEngine.cpp:12247-12255``). The script runs after that, at the end of
the editor's first frame, before the map is loaded.

The proof is what Unreal itself answers at the end of the warm-up. A limit
that was not in force is reported and does not fail the job: it lowers a
risk, and the warm-up it could not protect went well.
"""
import logging
from pathlib import Path
from typing import Optional

from sethlans_worker_agent.unreal_executor import queue_prep, system_table

logger = logging.getLogger(__name__)
UNKNOWN = 'unknown'


def limit() -> Optional[int]:
    """The frames per second the warm-up may draw on this system; ``None``: no limit is set."""
    return system_table.current().warmup_max_fps


def forget(params: dict, result_path) -> None:
    """Remove the result of an earlier warm-up of the job, so it cannot speak for the next one."""
    if 'max_fps' in params:
        Path(result_path).unlink(missing_ok=True)


def note(params: dict, result_path, summary) -> None:
    """Report the limit Unreal had at the end of the warm-up, and the frames per second it drew."""
    if 'max_fps' not in params:
        return
    wanted, result = params['max_fps'], queue_prep.load(result_path) or {}
    value, rate = result.get('max_fps', UNKNOWN), result.get('frames_per_second', UNKNOWN)
    summary.set('warmup_max_fps', value)
    summary.set('warmup_frames_per_second', rate)
    if value == str(wanted):
        logger.info("Unreal warm-up: the limit of %s frames per second was in force (%s drawn).", wanted, rate)
        return
    text = f"The warm-up's limit of {wanted} frames per second was not in force at its end"
    logger.warning("%s (Unreal has t.MaxFPS %r).", text, value)
    summary.warn(f"{text}.")

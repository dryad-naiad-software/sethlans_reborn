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

Unreal can also crash after the warm-up, while it closes (#820: in the end of its Python). Everything the warm-up
asked for is finished then, because its script waits for it before its last line. ``check`` lets such a warm-up count,
with a warning. A cache entry that was still being written can be missing afterwards, and the render makes it again;
in the file cache it is never half there, because Unreal writes it under another name and then renames it.

The project's own code can write the result file, so only plain numbers are taken from it.
"""
import logging
import re
from pathlib import Path
from typing import Iterator

from sethlans_worker_agent.unreal_executor import log_validation, queue_prep, render_check
from sethlans_worker_agent.unreal_executor.log_tail import iter_log_lines
from sethlans_worker_agent.unreal_executor.runner_types import WARMUP_SUCCESS

logger = logging.getLogger(__name__)
MAX_TIMES = 5
CRASH_RULE = 'critical_error'
CRASHED = "Unreal crashed while closing after the warm-up. The warm-up itself had finished and counts."
# Also what no fatal rule knows. The second is Unreal's own line for a render thread that hangs, maybe on the card.
_GRAPHICS_ERROR = re.compile(r'Log(?:D3D12|Vulkan)?RHI: (?:Error|Fatal)|GameThread timed out waiting for ')


def forget(result_path) -> None:
    """Remove the result of an earlier warm-up of the job, so it cannot speak for the next one."""
    Path(result_path).unlink(missing_ok=True)


def _only_crashed_after_the_end(log_path, max_bytes: int) -> bool:
    """The whole log: the script's last line comes before the first fatal one, and nothing but a crash is in it."""
    scan, rules, finished = log_validation.LogScan(), log_validation.fatal_rules(), False
    try:
        if Path(log_path).stat().st_size > max_bytes:
            return False
        for text in iter_log_lines(log_path):
            fatal = log_validation.scan_line(text, scan, rules)
            if _GRAPHICS_ERROR.search(text) or (fatal and not finished):
                return False
            finished = finished or WARMUP_SUCCESS.search(text) is not None
    except OSError:
        return False
    return scan.fatal_hits() == [CRASH_RULE]


def _crashed_while_closing(run, result_path, max_bytes: int) -> bool:
    outcome = run.outcome
    crashed = (outcome.reason == 'fatal' and outcome.fatal_rule == CRASH_RULE
               or outcome.reason == 'exited' and outcome.exit_code not in (0, None))
    if not crashed or outcome.card_report or run.memory_ran_out or not run.zen_ok:
        return False
    if outcome.adapter_found and outcome.adapter_chosen is None:  # it never said which card it took
        return False
    if (queue_prep.load(result_path) or {}).get('ok') is not True:
        return False
    return _only_crashed_after_the_end(run.log_path, max_bytes)


def check(run, result_path, summary, max_bytes: int) -> None:
    """Raise ``JobFailure`` unless the warm-up counts. ``run``: its ``phases.PhaseRun``; ``result_path``: what its
    script wrote (``forget`` removed an earlier one). A crash counts only after the script was done and when no line
    is about the graphics card."""
    if _crashed_while_closing(run, result_path, max_bytes):
        logger.warning("%s", CRASHED)
        summary.warn(CRASHED)
        return
    render_check.check_warmup(run.outcome)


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

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Texture streaming switched on by the farm, worker side (#732).

A preset that has texture streaming off can need more memory than a card
has. The manager then sends that card kind a second pilot with streaming on
(``unreal.force_texture_streaming``), and marks the result it leaves
(``streaming_forced``), so the jobs that use the result render the same way
(``job_flow.UeFlow.force_streaming``). The prep script makes the change, on
the farm's copies of the preset only.

* ``project_off``: whether the console variables the farm sends switch
  streaming off. The Game Overrides setting never sets ``r.TextureStreaming``,
  so such a project renders without it whatever the preset says.
* ``seen``: what a forced pilot really rendered with, from its render log
  (#826). The prep makes Unreal print ``r.TextureStreaming`` at the start of
  every queue job, once the preset's settings are applied. Unreal itself sets
  it to 0 where the graphics interface cannot stream
  (``ContentStreaming.cpp:1249-1256``), so the value says what the render
  does. The CSV capture is no source: a short test leaves it empty
  (``pilot_csv``).
* ``reserve_mb``: what a forced pilot's peak gets on top. With streaming, the
  loading spike of the first frames can be gone, so later frames can need more
  than the short test saw. A fixed amount: the growth depends on the project,
  not on the card. It never takes the figure past the card's own memory.
"""
import logging
import re
from typing import Iterable, Optional, Tuple

from sethlans_worker_agent.unreal_executor import cvars
from sethlans_worker_agent.unreal_executor.log_tail import iter_log_lines
from shared.unreal import render_context, vram_gate

logger = logging.getLogger(__name__)

CVAR = 'r.TextureStreaming'
PREP_KEY = 'force_texture_streaming'  # the prep params' key; absent unless the job is forced
ON, OFF = 'fully_load', 'off'         # two of render_context.TEXTURE_STREAMING_VALUES
# Unreal's answer to a variable's bare name (ConsoleManager.cpp:3247). A line that sets the variable has no "LastSetBy".
# Anchored to the line start (Unreal's optional "[time][frame]"), so the same text inside another line does not count.
ANSWER = re.compile(r'^(?:\[[^\]]*\]\[\s*\d+\])?' + re.escape(CVAR) + r' = "(-?\d{1,9})"\s+LastSetBy: ')


def project_off(merged: Iterable[Tuple[str, str]]) -> bool:
    """The merged console variables set ``r.TextureStreaming`` to 0 (names compare without case)."""
    return any(name.casefold() == CVAR.casefold() and cvars.same_value('0', value) for name, value in merged)


def seen(render_log) -> str:
    """The word a forced pilot reports: ``off`` when one queue job had it off, ``unknown`` without an answer (or log).

    A console variable track in the sequence, or a second enabled console variable setting of the preset, can change
    the value after the answer; then only the reported word is wrong, never the verdict."""
    if render_log is None:
        return render_context.UNKNOWN
    try:
        answers = [int(match.group(1)) for match in map(ANSWER.match, iter_log_lines(render_log)) if match]
    except OSError as exc:
        logger.warning("The render log could not be read for %s: %s", CVAR, exc)
        return render_context.UNKNOWN
    if not answers:
        return render_context.UNKNOWN
    return ON if all(answers) else OFF


def reserve_mb(peak_mb: int, baseline_mb: int, total_mb: Optional[int]) -> int:
    """How much of ``STREAMING_RESERVE_MB`` goes on ``peak_mb``: all of it, or what the card has left."""
    if total_mb is None:
        return vram_gate.STREAMING_RESERVE_MB
    return min(vram_gate.STREAMING_RESERVE_MB, max(0, total_mb - peak_mb - baseline_mb))

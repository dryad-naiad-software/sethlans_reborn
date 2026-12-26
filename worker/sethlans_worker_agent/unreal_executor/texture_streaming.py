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
* ``seen``: what a forced pilot really rendered with, from its capture's
  streaming pool: 0 on every row without streaming, above 0 with it.
* ``reserve_mb``: what a forced pilot's peak gets on top. With streaming, the
  loading spike of the first frames can be gone, so later frames can need more
  than the short test saw. A fixed amount: the growth depends on the project,
  not on the card. It never takes the figure past the card's own memory.
"""
from typing import Iterable, Optional, Tuple

from sethlans_worker_agent.unreal_executor import cvars
from shared.unreal import render_context, vram_gate

CVAR = 'r.TextureStreaming'
PREP_KEY = 'force_texture_streaming'  # the prep params' key; absent unless the job is forced
ON, OFF = 'fully_load', 'off'         # two of render_context.TEXTURE_STREAMING_VALUES


def project_off(merged: Iterable[Tuple[str, str]]) -> bool:
    """The merged console variables set ``r.TextureStreaming`` to 0 (names compare without case)."""
    return any(name.casefold() == CVAR.casefold() and cvars.same_value('0', value) for name, value in merged)


def seen(pool_peak_mb: Optional[float]) -> str:
    """The word a forced pilot reports; ``None`` (no capture, or no such column) is ``unknown``."""
    if pool_peak_mb is None:
        return render_context.UNKNOWN
    return ON if pool_peak_mb > 0 else OFF


def reserve_mb(peak_mb: int, baseline_mb: int, total_mb: Optional[int]) -> int:
    """How much of ``STREAMING_RESERVE_MB`` goes on ``peak_mb``: all of it, or what the card has left."""
    if total_mb is None:
        return vram_gate.STREAMING_RESERVE_MB
    return min(vram_gate.STREAMING_RESERVE_MB, max(0, total_mb - peak_mb - baseline_mb))

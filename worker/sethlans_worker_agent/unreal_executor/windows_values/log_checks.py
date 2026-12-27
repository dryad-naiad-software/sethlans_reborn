# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What the log of a finished start means for the job (#755).

Only for a start that opens a graphics card (a render, a warm-up, a sound job, a
memory test). Never for the log of the preparing start: it runs without a card,
where Unreal says that ray tracing is disabled and names no shader model.

Each function returns a text for people, or ``''`` when all is well:

* ``picture`` (``shader_model``, UL-PIC-1, and ``ray_tracing``, UL-PIC-3) and
  ``sound`` (UL-SND-1): this computer refuses the project;
* ``denoiser`` (UL-PIC-5): the render failed;
* ``videos`` (UL-PIC-6): a warning, the render counts as done.
"""
from typing import Mapping

from sethlans_worker_agent.unreal_executor.windows_values import key_table
from sethlans_worker_agent.unreal_executor.windows_values.log_lines import LogFacts
from sethlans_worker_agent.unreal_executor.windows_values.wording import say

SM6_PLATFORM, SM6_LEVEL = 'VULKAN_SM6', 'SM6'
NAMED_VIDEOS = 3

NO_SM6 = ("Unreal did not run at shader model 6 with this graphics card and driver. Render this project on another "
          "computer.")
NO_RAY_TRACING = ("This project uses ray tracing, but Unreal did not turn it on with this graphics card and driver{reason}. "
                  "Render this project on another computer.")
NO_SOUND_PLUGIN = ("This project uses the sound plugin {name} ({key}), which Unreal did not load on {system}. The farm "
                   "renders its sound on Windows only.")
NO_DENOISER = "Unreal could not create the project's denoiser, so the picture is not as planned."
VIDEOS = "This project shows videos that do not play on {system}: {names}. Use an image sequence."


def shader_model(facts: LogFacts) -> str:
    return '' if (facts.sm6_platform, facts.feature_level) == (SM6_PLATFORM, SM6_LEVEL) else NO_SM6


def ray_tracing(facts: LogFacts, wanted: bool, mode: str) -> str:
    """``wanted`` and ``mode``: ``check.ProjectValues``. Off by the project's own switches is no fault."""
    if not wanted or facts.ray_tracing == 'by_setting':
        return ''
    if facts.ray_tracing == 'enabled' and (mode != key_table.FULL or facts.ray_tracing_shaders == 'enabled'):
        return ''
    reason = facts.driver_reason or facts.ray_tracing_reason
    return NO_RAY_TRACING.format(reason=f" ({reason.rstrip('.')})" if reason else '')


def picture(facts: LogFacts, wanted: bool, mode: str, finished: bool = True) -> str:
    """Both picture checks. A start that did not finish well may have ended before it wrote the lines, so then only
    what the log does say refuses, and its own failure is reported otherwise."""
    if finished or facts.feature_level not in ('', SM6_LEVEL):
        found = shader_model(facts)
        if found:
            return found
    return ray_tracing(facts, wanted, mode) if finished or facts.ray_tracing == 'disabled' else ''


def sound(facts: LogFacts, plugins: Mapping[str, str], system: str) -> str:
    """``plugins``: the names the project gives (``check.ProjectValues.sound_plugins``)."""
    for key, name in plugins.items():
        if facts.sound_plugins.get(key, '').lower() != name.lower():
            return say(NO_SOUND_PLUGIN, name=name, key=key, system=system)
    return ''


def denoiser(facts: LogFacts) -> str:
    return NO_DENOISER if facts.denoiser_failed else ''


def videos(facts: LogFacts, system: str) -> str:
    """One warning for all videos, with the file names of the first few."""
    names = facts.videos
    if not names:
        return ''
    more = f" and {len(names) - NAMED_VIDEOS} more" if len(names) > NAMED_VIDEOS else ''
    return VIDEOS.format(system=system, names=', '.join(names[:NAMED_VIDEOS]) + more)

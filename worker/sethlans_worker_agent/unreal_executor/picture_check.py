# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Did a start render what the project looks and sounds like on Windows? (#755)

For the starts that open a graphics card, a warm-up and a render of any job, on
a system whose project was judged by ``project_check`` (``values`` is ``None``
elsewhere, and nothing is read). Never for a preparing start, which has no card.

* ``explains_failure`` goes around the checks of a start that may have failed.
  When the log says that Unreal ran at another shader model or without the ray
  tracing the project needs, that is why, and the job is ``Refused``; else the
  failure keeps its own reason.
* ``accept`` comes after ``card_watch.accept``: the log of another card says
  nothing about this one. A good log is needed then (UL-PIC-1, UL-PIC-3), and
  for a sound render also the project's sound plugins (UL-SND-1). A denoiser that
  could not be made fails a picture (UL-PIC-5); videos that do not play are a
  warning (UL-PIC-6).

A refusal from here is about the job's card, or about the sound alone, so the
project is not refused as a whole.
"""
from contextlib import contextmanager

from sethlans_worker_agent.unreal_executor import system_table
from sethlans_worker_agent.unreal_executor.outcomes import JobFailure, Refused
from sethlans_worker_agent.unreal_executor.windows_values import log_checks, log_lines

UNREADABLE = "The Unreal log could not be read ({kind})."


def _found_in_failed(values, run) -> str:
    try:
        facts = log_lines.read(run.log_path)
    except OSError:
        return ''   # it ended before Unreal wrote one
    return log_checks.picture(facts, values.ray_tracing, values.ray_tracing_mode, finished=False)


@contextmanager
def explains_failure(values, run):
    """``run``: the start's ``phases.PhaseRun``."""
    try:
        yield
    except JobFailure as failure:
        refusal = '' if values is None else _found_in_failed(values, run)
        if refusal:
            raise Refused(refusal) from failure
        raise


def accept(values, run, summary, is_audio: bool) -> None:
    """Before the result of a good start is used."""
    if values is None:
        return
    try:
        facts = log_lines.read(run.log_path)
    except OSError as exc:
        raise JobFailure(UNREADABLE.format(kind=type(exc).__name__)) from exc
    system, is_render = system_table.label(), run.phase == 'render'
    refusal = log_checks.picture(facts, values.ray_tracing, values.ray_tracing_mode)
    if not refusal and is_audio and is_render:
        refusal = log_checks.sound(facts, values.sound_plugins, system)
    if refusal:
        raise Refused(refusal)
    if not is_render:
        return
    fault = '' if is_audio else log_checks.denoiser(facts)
    if fault:
        raise JobFailure(fault)
    videos = log_checks.videos(facts, system)
    if videos:
        summary.warn(videos)

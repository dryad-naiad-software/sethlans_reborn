# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
May this project be rendered on this system, and with which Windows values? (#755)

``before_start`` runs once per job, after the work copy is ready and before any
start, on a system whose ``system_table`` record says ``needs_windows_values``
(on Windows nothing is read and nothing changes). It reads the project and the
engine (``windows_values.check``) and returns the ``ProjectValues`` of the job,
or raises:

* ``Refused``: this computer does not render the project. What the project's
  files cause also goes to ``refused_projects`` (``SYSTEM``): no other job of
  it is taken here, except one that lists shots, and the manager is told, for
  as long as the project is kept there. What the driver of the job's card
  causes does not, because another card may have another driver; the manager
  then knows from the failed memory test of that card kind.
* ``JobFailure`` of the machine when a file cannot be read.

A job that lists shots needs no picture, so only the project's code and plugins
are looked at. ``with_values`` puts the values on the command line of every
start of the job. What the log of a start says is judged in ``picture_check``.
"""
from dataclasses import replace
from typing import Optional

from sethlans_worker_agent.cards import vulkan_state
from sethlans_worker_agent.unreal_executor import refused_projects, system_table
from sethlans_worker_agent.unreal_executor.outcomes import REFUSED, JobFailure, Refused
from sethlans_worker_agent.unreal_executor.windows_values import check, systems

UNREADABLE = "The project could not be checked before the start: {reason}"


def _refuse_project(params, message: str) -> Refused:
    refused_projects.refuse(refused_projects.SYSTEM, refused_projects.project_key(params), params.asset_id)
    return Refused(message)


def guard_failure(guard, params) -> JobFailure:
    """The failure for a ``zen_guard.ZenGuardResult`` that is not ok."""
    return _refuse_project(params, guard.message) if guard.kind == REFUSED else JobFailure(guard.message, guard.kind)


def _read(params, engine_root, uproject, card_key: Optional[str], target) -> check.ProjectValues:
    if params.is_shots:
        return check.check_code(engine_root, uproject, target)
    card = vulkan_state.entry(card_key) if card_key else None
    return check.check_project(engine_root, uproject, params.merged, card=card, target=target)


def before_start(params, engine_root, uproject, card_key: Optional[str], summary) -> Optional[check.ProjectValues]:
    """``uproject``: the file in the job's work copy; ``None`` where Unreal reads the Windows values itself."""
    record = system_table.current()
    if not record.needs_windows_values:
        return None
    try:
        values = _read(params, engine_root, uproject, card_key, systems.TARGETS[record.name])
    except OSError as exc:
        raise JobFailure(UNREADABLE.format(reason=exc)) from exc
    for text in (*values.refusals[1:], *values.warnings):
        summary.warn(text)
    if values.refusals:
        raise _refuse_project(params, values.refusals[0]) if values.for_every_card else Refused(values.refusals[0])
    summary.set('windows_values', values.summary)
    return values


def with_values(ctx, values: Optional[check.ProjectValues]):
    """The launch context with the entries every start of the job carries."""
    return ctx if values is None else replace(ctx, engine_settings=ctx.engine_settings + values.entries)

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The ``delivery.Outcome`` of an expected Unreal job failure (Unreal foundation FR-UE-2, FR-UE-17;
moved out of ``job_run`` for the 300-line limit).

``outcome_for(exc, cause, summary, disable_until_restart)``: ``JobFailure`` -> ``error``
(``Refused``: also in the summary, ``refused=``);
``LocalConflict`` -> ``release`` with its reason; ``Cancelled`` and ``AbortedError`` -> ``cancel``
(the run's cause first); ``ShareUnavailableError`` -> ``share``; ``CacheUnavailableError`` disables
Unreal until restart and is an ``error``; ``SurvivorsLeft`` -> ``survivors``; an unconfined launch
marks the summary's ``job_object`` failed; a refused command line or isolation -> ``error`` with
``"Unreal launch refused: "``; anything else listed in ``EXPECTED`` -> ``error`` with its text.

``with_card_fault(outcome, runner)`` is the last word on a job that fails: its kind is ``card_fault`` when it made
this worker refuse the project (#785).
"""
from dataclasses import replace
from typing import Callable

from sethlans_worker_agent.project_archive.errors import (
    AbortedError, ArchiveError, CacheUnavailableError, ShareUnavailableError)
from sethlans_worker_agent.unreal_executor import refused_projects, user_state
from sethlans_worker_agent.unreal_executor.command import CommandError
from sethlans_worker_agent.unreal_executor.delivery import Outcome
from sethlans_worker_agent.unreal_executor.outcomes import (
    CARD_FAULT, CARD_FULL, MACHINE, Cancelled, CardStopped, IsolationFailure, JobFailure, LocalConflict, Refused,
    SurvivorsLeft)
from sethlans_worker_agent.unreal_executor.runner_types import SURVIVORS_MESSAGE, UnconfinedLaunchError

EXPECTED = (JobFailure, LocalConflict, Cancelled, AbortedError, ShareUnavailableError, ArchiveError,
            SurvivorsLeft, UnconfinedLaunchError, CommandError, user_state.IsolationError)


def filled_the_card(params, runner) -> bool:
    """#788: a render job whose last start ended because the graphics card's memory was full.

    That start may be a warm-up, on purpose: the manager decides by whether the memory report reopened the result.
    """
    runs = getattr(runner, 'runs', ())
    return params.kind == 'render' and bool(runs) and getattr(runs[-1], 'memory_ran_out', False) is True


def _kind(exc: JobFailure, card_full: bool) -> str:
    """A card that stopped answering or a failed isolation is never the memory's doing."""
    if card_full and exc.kind == MACHINE and not isinstance(exc, (CardStopped, IsolationFailure)):
        return CARD_FULL
    return exc.kind


def with_card_fault(outcome: Outcome, runner) -> Outcome:
    """#785: ``outcome``, with the kind ``card_fault`` when the job fails and a card that stopped answering in one of
    its starts made this worker refuse the project (a hang, or the third fault in a row, ``not_offered``).

    A single fault can be chance and stays ``machine``. Programs that did not exit after a hang count too: the card
    is what holds them.
    """
    if outcome.kind not in ('error', 'survivors') or outcome.failure_kind != MACHINE:
        return outcome
    faulted = any(run.outcome.card_report for run in getattr(runner, 'runs', ()))
    if faulted and refused_projects.refused_for_card(runner.project):
        return replace(outcome, failure_kind=CARD_FAULT)
    return outcome


def outcome_for(exc: Exception, cause: Callable[[], str], summary, disable_until_restart: Callable[[str], None],
                card_full: bool = False):
    """The ``Outcome`` of one of ``EXPECTED`` (anything else propagates after the cleanup).

    ``card_full`` (:func:`filled_the_card`): the manager may let this machine try again after a new memory test.
    """
    if isinstance(exc, Refused):
        summary.set('refused', exc.message)
    if isinstance(exc, JobFailure):
        return Outcome('error', exc.message, failure_kind=_kind(exc, card_full))
    if isinstance(exc, LocalConflict):
        return Outcome('release', exc.message, exc.reason)
    if isinstance(exc, (Cancelled, AbortedError)):
        return Outcome('cancel', reason=cause() or getattr(exc, 'cause', 'canceled'))
    if isinstance(exc, ShareUnavailableError):
        return Outcome('share', str(exc) or 'share unavailable')
    if isinstance(exc, CacheUnavailableError):
        disable_until_restart(str(exc))
    if isinstance(exc, SurvivorsLeft):
        return Outcome('survivors', SURVIVORS_MESSAGE)
    if isinstance(exc, UnconfinedLaunchError):
        summary.set('job_object', 'failed')
    if isinstance(exc, (CommandError, user_state.IsolationError)):
        return Outcome('error', f"Unreal launch refused: {exc}")
    return Outcome('error', str(exc))

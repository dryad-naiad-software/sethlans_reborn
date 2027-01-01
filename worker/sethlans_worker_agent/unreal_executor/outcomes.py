# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How an Unreal job ends, before it is turned into a ``RenderResult``
(Unreal foundation FR-UE-2, FR-UE-17, FR-UE-25).

The phases raise one of these; ``job_run`` maps them:

* ``JobFailure(message, kind)``: a content or render failure -> ``ERROR`` with
  ``message`` (a pilot's message gets the ``"Pilot render failed: "``
  prefix);
* ``IsolationFailure(message)``: a ``JobFailure`` of the farm's isolation
  (the Zen/ini guard before a launch, the Zen log verification after one),
  never caused by the card's memory, so a pilot never turns it into a
  measurement (``pilot_flow.after_failure``);
* ``Refused(message)``: a ``JobFailure`` of kind ``REFUSED``: this computer cannot render the project as on Windows
  (``project_check``, ``picture_check``, #755). The manager counts no try and gives the work to another machine; the
  summary says why (``refused=``), and no memory report is sent;
* ``CardStopped(message)``: a ``JobFailure`` because the graphics card stopped answering (#756, #783): an ordinary failed
  try, but, as with ``IsolationFailure``, never a pilot's measurement;
* ``LocalConflict(reason, message)``: a local, transient condition (a
  foreign listener on the Zen port, a failed known-folder check, the
  pilot's freed-memory, sampling-gap or other-programs rule) -> ``release/`` with
  ``reason`` (``dispatch_failed`` before the first launch, else
  ``local_conflict``; ``main_memory_low``: the younger of two Unreal jobs
  on a computer short of main memory, #803), ``released=True``;
* ``Cancelled(cause)``: ``'canceled'`` -> ``CANCELED``; ``'shutdown'`` ->
  ``release/`` with ``shutdown``; ``'reassigned'`` -> nothing reported;
* ``SurvivorsLeft(survivors)``: UE processes did not exit (FR-UE-11).
"""
from typing import Tuple

PILOT_PREFIX = "Pilot render failed: "
MACHINE = 'machine'
PROJECT = 'project'
REFUSED = 'refused'
CARD_FULL = 'card_full'  # a render filled the graphics card's memory (#788); set by ``job_outcome``
# The graphics card stopped answering and this worker refuses the project for it (#785); set by ``job_outcome``.
CARD_FAULT = 'card_fault'


class JobFailure(Exception):
    """``kind`` (RT-12): ``PROJECT`` only when the same project fails the same way on every machine, else ``MACHINE``
    (``REFUSED``: use ``Refused``)."""

    def __init__(self, message: str, kind: str = MACHINE):
        self.message = str(message)
        self.kind = kind
        super().__init__(self.message)


class IsolationFailure(JobFailure):
    """The farm's isolation failed (Zen/ini guard, Zen log); a failure, never a memory figure. Always ``MACHINE``."""

    def __init__(self, message: str):
        super().__init__(message, MACHINE)


class Refused(JobFailure):
    """This computer does not render the project; never a memory figure."""

    def __init__(self, message: str):
        super().__init__(message, REFUSED)


class CardStopped(JobFailure):
    """The graphics card stopped answering during the start; never a memory figure. Always ``MACHINE``."""

    def __init__(self, message: str):
        super().__init__(message, MACHINE)


class LocalConflict(Exception):
    def __init__(self, reason: str, message: str):
        self.reason = reason
        self.message = str(message)
        super().__init__(self.message)


class Cancelled(Exception):
    def __init__(self, cause: str):
        self.cause = cause
        super().__init__(f"Unreal job stopped ({cause}).")


class SurvivorsLeft(Exception):
    def __init__(self, survivors: Tuple[Tuple[int, str], ...]):
        self.survivors = tuple(survivors)
        super().__init__(f"Unreal processes did not exit: {self.survivors}")


def pilot_message(message: str) -> str:
    """FR-UE-25 "Failure": every pilot failure reads ``Pilot render failed: <reason>``."""
    return message if message.startswith(PILOT_PREFIX) else PILOT_PREFIX + message

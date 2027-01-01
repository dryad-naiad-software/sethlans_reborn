# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A version of an Unreal project that stopped graphics cards is on hold (#785): what that means for its jobs.

A version is one ``Asset``: a project sent again is a new one and is not on hold.  While
``Asset.card_hold_since`` is set, nothing of it that opens a graphics card is given out, as if its project
were paused; ``shots`` jobs open none and go on, and a running job finishes.  The hold ends no job.  It is set
and lifted by ``services/card_hold``.
"""

from django.db.models import Q

from .constants import UnrealKind

# So many different machines had to give the version up before it is held.  Never 1: one machine may be the bad one.
HOLD_MACHINES = 2
# Names no machine: persons read it, on the project's page and as the reason on each waiting job.
HOLD_NOTE = (f"Stopped: this version made the graphics cards of {HOLD_MACHINES} machines stop answering. Change the "
             "project and send it again, or ask an admin to let it go on.")


def not_held_q():
    """The jobs that no hold keeps back, on a Job query."""
    return Q(asset__card_hold_since__isnull=True) | Q(unreal_kind=UnrealKind.SHOTS)


def waits_for_admin(job):
    """Whether ``job`` is not given out because its version is on hold."""
    return job.unreal_kind != UnrealKind.SHOTS and job.asset.card_hold_since is not None

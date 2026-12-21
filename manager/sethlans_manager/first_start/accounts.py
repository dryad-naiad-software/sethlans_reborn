# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
First-start step: every person has an ``Account`` (UR-AC-1).

The migration made the rows for the users that existed. The first admin of
a new database, and an admin made by ``createsuperuser``, have none yet;
this step makes them while each user row is locked. Worker agents' service
users get none. It does nothing when every person has one.
"""
import logging

logger = logging.getLogger(__name__)


def ensure_person_accounts() -> int:
    """Make the missing ``Account`` rows. Returns how many were made."""
    from workers.services.accounts import ensure_all_accounts

    made = ensure_all_accounts()
    if made:
        logger.info("Made %d account row(s) for people that had none", made)
    return made

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The "certificate was replaced" alert (#932).

Machines and connected computers trust the manager's certificate by its
fingerprint; with another certificate they can no longer connect. The manager
makes a new one when the files are missing, and an admin can set an own one.

:func:`check_for_server` runs once at each normal start, before the listeners.
``ManagerSettings.known_certificate`` is the fingerprint the farm trusts,
``alerted_certificate`` the one the last alert was about ('' when none):

* the known one, or the first ever: no alert, and an open one is cleared;
* another one: one alert, and the known one stays, so putting its files back
  clears the alert at that start;
* the alert was read or deleted: from the next start on, its certificate is
  the known one, unless that start has the old one back;
* nobody trusts a certificate yet (no machine, no connected computer): the
  new one is known, without an alert. The manager's own local worker does not
  count: ``first_start.local_worker`` has given it the new fingerprint.

Setup mode has no database and never comes here.
"""
import logging

from django.db import transaction
from django.utils import timezone

from ..constants_worker import NotificationKind
from ..models import ClientToken, ManagerSettings, Notification, Worker
from ..video_retry import DATABASE_ERRORS, repeat_at_start

logger = logging.getLogger(__name__)

LINK = '/workers'
MESSAGE = (
    "The manager's certificate has changed. "
    "Machines and computers that were added with the other certificate cannot connect. "
    "Put the other certificate files back from a backup and restart Sethlans, "
    "or add those machines and connect those computers again."
)


def _somebody_trusts_it():
    return Worker.objects.filter(set_up_with_manager=False).exists() or ClientToken.objects.exists()


def _next_state(known, alerted, current, is_open):
    """``(known, alerted, raise an alert)`` after a start with ``current``."""
    if alerted and not is_open and current != known:
        known, alerted = alerted, ''  # an admin saw it: the farm was told to trust that one
    if current == known or not known or not _somebody_trusts_it():
        return current, '', False
    return known, current, alerted != current


def check_certificate(current):
    """Compare the fingerprint ``current`` with the known one; return whether an alert was raised."""
    with transaction.atomic():
        row = ManagerSettings.objects.filter(pk=1)
        before = row.values_list('known_certificate', 'alerted_certificate').first()
        if before is None:
            return False
        open_alerts = Notification.objects.filter(
            kind=NotificationKind.CERTIFICATE_CHANGED, acknowledged_at__isnull=True)
        known, alerted, is_new = _next_state(*before, current, open_alerts.exists())
        if (known, alerted) != before:
            row.update(known_certificate=known, alerted_certificate=alerted)
        if is_new or not alerted:
            open_alerts.update(acknowledged_at=timezone.now())
        if is_new:
            Notification.objects.create(kind=NotificationKind.CERTIFICATE_CHANGED, message=MESSAGE, link=LINK)
            logger.warning("%s", MESSAGE)
    return is_new


def check_for_server():
    """The serving process's start hook; a database error never stops the start."""
    from sethlans_manager import runtime_state

    current = runtime_state.cert_fingerprint
    if not current:
        return
    try:
        repeat_at_start(lambda: check_certificate(current))
    except DATABASE_ERRORS as exc:
        logger.warning("The certificate could not be compared with the last one: %s", exc)

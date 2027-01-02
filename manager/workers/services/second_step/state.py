# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Turning the second step on and off. ``clear`` is the one function every way of turning it off
uses (the person, an admin, the command on the manager's computer, the setup page's "Replace
its password").
"""
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from ...models import BackupCode, ClientPairingCode, KnownComputer, SecondStep
from .. import login_limits
from . import backup_codes, session_mark


def _drop_old_access(user_pk: int) -> None:
    """What was given out under the old state must not outlive it; connected editors stay."""
    KnownComputer.objects.filter(user_id=user_pk).delete()
    ClientPairingCode.objects.filter(user_id=user_pk, used_at__isnull=True).delete()


@sensitive_variables()
def turn_on(user_pk: int, sealed_secret: str, step: int) -> tuple[list[str], str]:
    """Turn it on, or put a new phone in the place of the old one; returns the new paper codes and the new mark.

    ``step`` is that of the code that proved the phone: it is used up. The same duties of the caller as for
    :func:`clear`; it also writes the mark into the session that goes on.
    """
    SecondStep.objects.update_or_create(user_id=user_pk, defaults={
        'secret': sealed_secret, 'last_used_step': step, 'turned_on_at': timezone.now()})
    codes = backup_codes.replace_set(user_pk)
    _drop_old_access(user_pk)
    mark = session_mark.renew(user_pk)
    login_limits.forget_phone_codes(user_pk)
    return codes, mark


def clear(user_pk: int) -> bool:
    """Turn the second step off; ``False``, and nothing changes, when it is off already.

    The paper codes, the remembered computers and the unused pairing codes go with it, and the account gets a
    new mark, which ends its sessions. Connected editors stay. The caller holds the user's row lock in an open
    transaction and writes the log line, since only it knows who asked.
    """
    if not SecondStep.objects.filter(user_id=user_pk).delete()[0]:
        return False
    BackupCode.objects.filter(user_id=user_pk).delete()
    _drop_old_access(user_pk)
    session_mark.renew(user_pk)
    login_limits.forget_phone_codes(user_pk)
    return True

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Turning the second step off: the one function every way uses (the person, an admin, the
command on the manager's computer, the setup page's "Replace its password").
"""
from ...models import BackupCode, ClientPairingCode, KnownComputer, SecondStep
from .. import login_limits
from . import session_mark


def clear(user_pk: int) -> bool:
    """Turn the second step off; ``False``, and nothing changes, when it is off already.

    The paper codes, the remembered computers and the unused pairing codes go with it, and the account gets a
    new mark, which ends its sessions. Connected editors stay. The caller holds the user's row lock in an open
    transaction and writes the log line, since only it knows who asked.
    """
    if not SecondStep.objects.filter(user_id=user_pk).delete()[0]:
        return False
    BackupCode.objects.filter(user_id=user_pk).delete()
    KnownComputer.objects.filter(user_id=user_pk).delete()
    ClientPairingCode.objects.filter(user_id=user_pk, used_at__isnull=True).delete()
    session_mark.renew(user_pk)
    login_limits.forget_phone_codes(user_pk)
    return True

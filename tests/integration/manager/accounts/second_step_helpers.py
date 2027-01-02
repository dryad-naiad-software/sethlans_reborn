# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Not a test module. Accounts with the second step on.
"""
from django.utils import timezone

from workers.models import KnownComputer, SecondStep
from workers.services.second_step import backup_codes, secret_box, session_mark, totp

SECRET = b'12345678901234567890'


def turn_on(user, *, secret=SECRET, last_used_step=0):
    """Turn the second step on for ``user`` with a known secret; returns the paper codes as shown."""
    SecondStep.objects.create(user=user, secret=secret_box.seal(user.pk, secret), last_used_step=last_used_step,
                              turned_on_at=timezone.now())
    session_mark.renew(user.pk)
    return backup_codes.replace_set(user.pk)


def phone_code(seconds, secret=SECRET):
    """The code the phone shows at this Unix time."""
    return totp.code_at(secret, totp.step_at(seconds))


def remember_computer(user, token_hash='a' * 64):
    """A remembered computer of ``user``."""
    user.refresh_from_db()
    now = timezone.now()
    return KnownComputer.objects.create(
        user=user, token_hash=token_hash, mark=session_mark.mark_of(user), browser='Firefox on Windows',
        password_state=user.get_session_auth_hash(), created_at=now, last_used_at=now)

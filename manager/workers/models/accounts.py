# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``Account``: what the manager knows about a person beyond the Django user (UR-AC-1).

Every person (an admin or a user) has one row. Worker agents are Django
users too and have none: ``workers.roles`` is the only judge of who is
who. The user row is the only account lock; an ``Account`` row is never
locked on its own.
"""

from django.conf import settings
from django.db import models


class AccountApproval(models.TextChoices):
    """Whether an admin has let the account in."""
    APPROVED = 'approved', 'Approved'
    PENDING = 'pending', 'Pending'


class NewProjectMode(models.TextChoices):
    """The page a person's new projects start on (#870)."""
    GUIDED = 'guided', 'Guided'
    ADVANCED = 'advanced', 'Advanced'


class Account(models.Model):
    """The person-level facts of one Django user (UR-AC-1)."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='account')
    username_key = models.CharField(
        max_length=150, unique=True,
        help_text="The username in lower case; it decides which names are taken.",
    )
    approval = models.CharField(
        max_length=16, choices=AccountApproval.choices, default=AccountApproval.APPROVED,
        help_text="A pending account's user is not active until an admin approves it.",
    )
    may_send_unreal = models.BooleanField(default=False, help_text="An admin lets this user send Unreal work.")
    must_change_password = models.BooleanField(
        default=False, help_text="Set when an admin made or reset the account; cleared by the own-password change.",
    )
    new_project_mode = models.CharField(
        max_length=16, choices=NewProjectMode.choices, default=NewProjectMode.GUIDED,
        help_text="The page a new project starts on; the user chooses it.",
    )
    session_mark = models.CharField(
        max_length=16, blank=True, default='', db_default='',
        help_text="Changes when the second step is turned on, replaced or turned off; a session with another mark is over.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )

    def __str__(self):
        return f"Account({self.username_key})"

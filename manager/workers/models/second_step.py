# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The second step at sign-in: the phone's secret, the paper codes and the remembered computers.

Everything belongs to one user and goes with that user. No secret, code or cookie value is
stored in clear: the secret is encrypted, the rest are hashes.
"""

from django.conf import settings
from django.db import models


class SecondStep(models.Model):
    """The phone of one user; no row means that the second step is off."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='second_step')
    secret = models.CharField(max_length=255, help_text="The secret of the phone, encrypted for this user.")
    last_used_step = models.BigIntegerField(help_text="The 30-second step of the last code used; a code works once.")
    turned_on_at = models.DateTimeField()

    def __str__(self):
        return f"Second step of user id={self.user_id}"


class BackupCode(models.Model):
    """One paper code, stored as its hash; a used one stays."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='backup_codes')
    code_hash = models.CharField(max_length=64)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'code_hash'], name='workers_backup_code_unique'),
        ]

    def __str__(self):
        return f"Paper code of user id={self.user_id}"


class KnownComputer(models.Model):
    """A browser that is not asked for the code for a while; its cookie is stored as a hash."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='known_computers')
    token_hash = models.CharField(max_length=64, unique=True)
    mark = models.CharField(max_length=16, help_text="The account's session mark when the computer was remembered.")
    password_state = models.CharField(
        max_length=64, help_text="The user's session hash then; another password makes the row void.",
    )
    browser = models.CharField(max_length=60, help_text="A plain browser name for the list.")
    created_at = models.DateTimeField()
    last_used_at = models.DateTimeField()

    def __str__(self):
        return f"Remembered computer of user id={self.user_id}"

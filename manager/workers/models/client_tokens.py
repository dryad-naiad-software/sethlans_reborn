# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Client pairing codes and client tokens (Blender add-on BA-MGR-1, Unreal
plugin UP-MGR-1).

A logged-in user makes a short-lived pairing code; an editor plug-in (the
Blender add-on or the Unreal plugin) redeems it once for a per-computer token.
Only SHA-256 hashes of codes and tokens are stored, never the values;
revoking a token deletes its row.  Both rows belong to the user who made
the code and go with that user (``CASCADE``).

The client kinds are kept apart (``client_kind``): a code works only for
its own kind, and each kind has its own allowed actions
(``workers/client_token_kinds.py``).
"""

from django.conf import settings
from django.db import models


class ClientKind(models.TextChoices):
    """The editor plug-ins that can pair with the manager."""
    BLENDER = 'blender', 'Blender'
    UNREAL = 'unreal', 'Unreal'


class ClientPairingCode(models.Model):
    """A one-time pairing code, stored as its hash (BA-MGR-2)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='client_pairing_codes',
    )
    client_kind = models.CharField(max_length=16, choices=ClientKind.choices)
    code_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.client_kind} pairing code of user id={self.user_id}"


class ClientToken(models.Model):
    """A connected computer's token, stored as its hash (BA-MGR-1, -5)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='client_tokens',
    )
    client_kind = models.CharField(max_length=16, choices=ClientKind.choices)
    name = models.CharField(max_length=64, help_text="The computer's name, as the client sent it.")
    key_hash = models.CharField(max_length=64, unique=True)
    key_prefix = models.CharField(max_length=12, help_text="The token's first characters, shown in the list.")
    client_version = models.CharField(max_length=32)
    host_version = models.CharField(max_length=32, help_text="The editor's version (Blender: blender_version).")
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    last_used_ip = models.GenericIPAddressField(null=True, blank=True)

    def __str__(self):
        return f"{self.client_kind} client '{self.name}' of user id={self.user_id}"

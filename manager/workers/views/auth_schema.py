# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Request and answer shapes of the enrollment key rotation (WM-KEY-1, WM-ADM-4)."""

from rest_framework import serializers


class RegenerateKeyRequest(serializers.Serializer):
    """Body of ``POST /api/auth/regenerate_enrollment_key/`` (optional)."""

    remove_pending = serializers.BooleanField(
        required=False, default=False,
        help_text="Also remove the workers waiting for approval (they enrolled with the old key).",
    )


class RegenerateKeyBadRequest(serializers.Serializer):
    """The 400 of the rotation: field errors, and the key was not rotated."""

    remove_pending = serializers.ListField(child=serializers.CharField(), help_text="Why the option was refused.")


class RegenerateKeyResponse(serializers.Serializer):
    """Answer of the rotation."""

    enrollment_key = serializers.CharField(help_text="The new key in display form (XXXX-XXXX-XXXX-XXXX).")
    removed_pending = serializers.IntegerField(help_text="Workers waiting for approval that were removed.")


class ManagerSummaryResponse(serializers.Serializer):
    """Answer of ``GET /api/manager/summary/`` (WM-KEY-2); never cached."""

    manager_url = serializers.CharField()
    admin_username = serializers.CharField()
    enrollment_key = serializers.CharField(help_text="The current key in display form (XXXX-XXXX-XXXX-XXXX).")
    cert_fingerprint = serializers.CharField()

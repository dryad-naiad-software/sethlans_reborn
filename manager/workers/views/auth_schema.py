# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Request and answer shapes of the enrollment key rotation (WM-KEY-1, WM-ADM-4)."""

from rest_framework import serializers

from ..models.accounts import NewProjectMode
from ..serializers.users import StrictBody

NEW_PROJECT_MODE_HELP = "How this user's new projects start: guided (step by step) or advanced (everything on one page)."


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


class LoginRequest(serializers.Serializer):
    """Body of ``POST /api/auth/login/`` (JSON only)."""

    username = serializers.CharField()
    password = serializers.CharField()


class SessionUserResponse(serializers.Serializer):
    """The signed-in user, from sign in and ``GET /api/auth/user/`` (UR-SI-1)."""

    username = serializers.CharField()
    is_staff = serializers.BooleanField(help_text="The Django flag; use ``is_admin`` for the role.")
    is_admin = serializers.BooleanField(help_text="An active admin that is not a worker agent (UR-AC-2).")
    may_send_unreal = serializers.BooleanField(help_text="An admin let this user send Unreal work.")
    must_change_password = serializers.BooleanField(
        help_text="True until the own-password change; every other route answers 403 password_change_required.",
    )
    new_project_mode = serializers.ChoiceField(
        choices=NewProjectMode.choices, help_text=NEW_PROJECT_MODE_HELP)


class CodedRefusal(serializers.Serializer):
    """The body of a coded refusal (UR-SI-6)."""

    code = serializers.CharField(help_text="For programs, such as waiting_for_approval.")
    detail = serializers.CharField(help_text="A plain sentence to show.")


class SignInRefusal(CodedRefusal):
    """The 403 of sign in; the two numbers come with second_step_required only."""

    expires_in = serializers.IntegerField(required=False, help_text="Seconds left to send the code.")
    manager_time = serializers.IntegerField(
        required=False, help_text="The manager's clock (Unix time), to compare with the browser's.")


class OwnPasswordRequest(serializers.Serializer):
    """Body of ``POST /api/auth/password/`` (UR-SI-4)."""

    current_password = serializers.CharField(trim_whitespace=False, write_only=True)
    new_password = serializers.CharField(trim_whitespace=False, write_only=True)


class NewProjectModeBody(StrictBody):
    """Body and answer of ``PUT /api/auth/new-project-mode/`` (#870)."""

    new_project_mode = serializers.ChoiceField(
        choices=NewProjectMode.choices, help_text=NEW_PROJECT_MODE_HELP)

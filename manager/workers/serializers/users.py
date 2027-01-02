# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Bodies and answers of sign-up and of managing accounts (UR-SI-5, UR-MG-1 to UR-MG-6).

Every body is strict: JSON types only, and an unknown key is a 400 naming it.
"""
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from rest_framework import serializers

from sethlans_manager.password_rules import password_problems

from ..account_names import new_username_problems
from .strict_fields import StrictBooleanField, StrictCharField, StrictIntegerField

EMAIL_TEXT = "Enter a valid email address."
EMAIL_LENGTH = 254


class StrictBody(serializers.Serializer):
    """A body that refuses keys it does not know."""

    def to_internal_value(self, data):
        if isinstance(data, dict):
            unknown = {key: ["Unknown field."] for key in data if key not in self.fields}
            if unknown:
                raise serializers.ValidationError(unknown)
        return super().to_internal_value(data)


class EmailField(StrictCharField):
    """An optional address, kept only for showing."""

    def __init__(self, **kwargs):
        kwargs.setdefault('required', False)
        kwargs.setdefault('allow_blank', True)
        kwargs.setdefault('max_length', EMAIL_LENGTH)
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        value = super().to_internal_value(data).strip()
        try:
            if value:
                validate_email(value)
        except DjangoValidationError:
            raise serializers.ValidationError(EMAIL_TEXT) from None
        return value


class NewAccountBody(StrictBody):
    """The name, password and email every new account is checked by (UR-AC-4, UR-AC-5)."""

    username = StrictCharField(max_length=150)
    password = StrictCharField(write_only=True)
    email = EmailField()

    def validate_username(self, value):
        problems = new_username_problems(value)
        if problems:
            raise serializers.ValidationError(problems)
        return value

    def validate(self, attrs):
        problems = password_problems(attrs.get('password'), attrs['username'], attrs.get('email', ''))
        if problems:
            raise serializers.ValidationError({'password': problems})
        return attrs


class SignUpRequest(NewAccountBody):
    """Body of ``POST /api/auth/signup/``."""


class CreateUserRequest(NewAccountBody):
    """Body of ``POST /api/users/``."""

    is_admin = StrictBooleanField(required=False, default=False)
    may_send_unreal = StrictBooleanField(required=False, default=False)


class ChangeUserRequest(StrictBody):
    """Body of ``PATCH /api/users/<id>/``; any of the keys."""

    email = EmailField()
    is_admin = StrictBooleanField(required=False)
    is_active = StrictBooleanField(required=False)
    may_send_unreal = StrictBooleanField(required=False)


class ResetPasswordRequest(StrictBody):
    """Body of ``POST /api/users/<id>/reset-password/``."""

    password = StrictCharField(write_only=True)


class AccountSettingsBody(StrictBody):
    """Body of ``PUT /api/account-settings/``: all three settings."""

    signup_enabled = StrictBooleanField()
    signup_needs_approval = StrictBooleanField()
    user_scene_limit_gb = StrictIntegerField(min_value=1, max_value=1_000_000, allow_null=True)


class AccountSettingsResponse(serializers.Serializer):
    """Answer of ``GET`` and ``PUT /api/account-settings/``."""

    signup_enabled = serializers.BooleanField()
    signup_needs_approval = serializers.BooleanField()
    user_scene_limit_gb = serializers.IntegerField(allow_null=True, help_text="GB in all; null for no limit.")


class SignUpStateResponse(serializers.Serializer):
    """Answer of ``GET /api/auth/signup/``."""

    enabled = serializers.BooleanField()
    needs_approval = serializers.BooleanField()


class SignUpResultResponse(serializers.Serializer):
    """Answer of ``POST /api/auth/signup/``: ``pending`` (waits for an admin) or ``active``."""

    state = serializers.CharField()


class UserRow(serializers.Serializer):
    """One account of ``GET /api/users/`` (UR-MG-1)."""

    id = serializers.IntegerField()
    username = serializers.CharField()
    email = serializers.CharField()
    role = serializers.CharField(help_text="admin or user.")
    state = serializers.CharField(help_text="active, pending or deactivated.")
    may_send_unreal = serializers.BooleanField()
    second_step = serializers.BooleanField(help_text="Whether signing in also asks for a code of the phone.")
    created_at = serializers.DateTimeField(allow_null=True)
    last_login = serializers.DateTimeField(allow_null=True)
    project_count = serializers.IntegerField()
    scene_bytes = serializers.IntegerField()


class MovedProjectsResponse(serializers.Serializer):
    """Answer of ``DELETE /api/users/<id>/`` (UR-MG-5)."""

    moved_projects = serializers.IntegerField()

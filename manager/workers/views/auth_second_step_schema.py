# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Request and answer shapes of the second step at sign-in (the phone code)."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.fields import empty

from ..serializers.strict_fields import StrictBooleanField
from ..serializers.users import StrictBody


@extend_schema_field(OpenApiTypes.STR)
class TypedCodeField(serializers.Field):
    """What a person typed, handed on as it came; ``None`` when it is missing.

    Never a field error: ``code`` is also the key of every refusal, so the errors of a field of this name could
    not be told from one. ``totp.read_typed`` refuses what is no code.
    """

    def run_validation(self, data=empty):
        return None if data is empty else data


class SecondStepSignInRequest(StrictBody):
    """Body of ``POST /api/auth/login/second-step/``."""

    code = TypedCodeField(
        write_only=True, help_text="The 6 digits from the phone, or a paper code; spaces and hyphens do not matter.")
    remember = StrictBooleanField(
        required=False, default=False, help_text="Do not ask for a code in this browser for 30 days.")


class KnownComputerRow(serializers.Serializer):
    """One remembered computer."""

    id = serializers.IntegerField()
    browser = serializers.CharField(help_text='Such as "Firefox on Windows".')
    created_at = serializers.DateTimeField()
    last_used_at = serializers.DateTimeField()
    expires_at = serializers.DateTimeField()
    this_computer = serializers.BooleanField(help_text="The asking session was made with it.")


class SecondStepState(serializers.Serializer):
    """Answer of ``GET /api/auth/second-step/``."""

    on = serializers.BooleanField()
    turned_on_at = serializers.DateTimeField(allow_null=True)
    backup_codes_left = serializers.IntegerField()
    computers = KnownComputerRow(many=True)

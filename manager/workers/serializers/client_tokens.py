# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Serializers of the pairing and client-token endpoints (Blender add-on BA-MGR-11,
Unreal plugin UP-MGR-2).

The request serializers are strict: a value must be a ``str`` (numbers are
not turned into text), and keys outside the kind's set are refused
(``REDEEM_KEYS``, ``strict_json.unknown_keys``).  The response serializers
document the answers in the OpenAPI schema.
"""

import re
from collections.abc import Mapping

from rest_framework import serializers

from shared.blend_reader.text import clean_str
from shared.unreal.builds import BUILD_RE

from ..client_token_kinds import HOST_VERSION_KEYS, REDEEM_KEYS
from ..models import ClientKind, ClientToken
from ..serializers_enrollment import ExactStringField
from ..services.client_pairing import normalize_code
from ..strict_json import unknown_keys

# ``^\d{1,4}\.\d{1,4}\.\d{1,4}$`` with ASCII digits only (``\d`` also matches other scripts' digits).
VERSION_RE = re.compile(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}")
VERSION_MESSAGE = "Use a version such as 4.2.0."
# An Unreal build, ``MAJOR.MINOR.PATCH-CHANGELIST`` (``shared/unreal/builds``), ASCII digits only.
UNREAL_BUILD_RE = re.compile(BUILD_RE, re.ASCII)
UNREAL_BUILD_MESSAGE = "Use an Unreal build such as 5.8.4-58902052."
UNREAL_BUILD_MAX_CHARS = 25
CODE_MAX_CHARS = 16
NAME_MAX_CHARS = 64
# A raw name longer than this is refused before cleaning.
NAME_RAW_MAX_CHARS = 256


def _unknown_keys_message(data, allowed):
    unknown = unknown_keys(data, allowed)
    return f"Unknown keys: {', '.join(unknown)}." if unknown else None


class CleanNameField(serializers.CharField):
    """The computer name: a ``str``, 1-64 characters after the text rule.

    Control, format (bidi and zero-width) and line or paragraph separator
    characters are removed (the scene reader's text rule, ``clean_str``),
    then surrounding white space.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault('max_length', NAME_MAX_CHARS)
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        if not isinstance(data, str) or len(data) > NAME_RAW_MAX_CHARS:
            raise serializers.ValidationError("Enter the computer's name (1-64 characters).")
        name = clean_str(data, max_chars=len(data)).strip()
        if not 1 <= len(name) <= NAME_MAX_CHARS:
            raise serializers.ValidationError("Enter the computer's name (1-64 characters).")
        return name


class PairingCodeRequestSerializer(serializers.Serializer):
    """Body of ``POST /api/client-pairing/``: none, or ``{"client_kind": "blender"|"unreal"}``."""

    client_kind = serializers.ChoiceField(choices=ClientKind.choices, required=False, default=ClientKind.BLENDER)

    def to_internal_value(self, data):
        if isinstance(data, Mapping):
            message = _unknown_keys_message(data, {'client_kind'})
            if message:
                raise serializers.ValidationError({'detail': message})
        return super().to_internal_value(data)


class PairingCodeSerializer(serializers.Serializer):
    """201 answer of ``POST /api/client-pairing/`` (BA-MGR-3)."""

    code = serializers.CharField(help_text="The code as XXXX-XXXX; it works once, for 10 minutes.")
    expires_at = serializers.DateTimeField()
    cert_fingerprint = serializers.CharField(help_text="SHA-256 of the manager's certificate, 64 lowercase hex.")


class PairingRedeemRequestSerializer(serializers.Serializer):
    """Body of ``POST /api/client-pairing/redeem/`` (BA-MGR-4).

    Exactly the keys of ``REDEEM_KEYS[client_kind]``; any other key is 400.
    The editor version (``HOST_VERSION_KEYS[client_kind]``: ``blender_version``
    or ``unreal_version``) is required for its kind only and is returned as
    ``host_version``.
    """

    code = serializers.CharField(max_length=CODE_MAX_CHARS, trim_whitespace=False)
    computer_name = CleanNameField()
    client_kind = serializers.ChoiceField(choices=ClientKind.choices)
    client_version = ExactStringField(VERSION_RE, VERSION_MESSAGE)
    blender_version = ExactStringField(
        VERSION_RE, VERSION_MESSAGE, required=False, help_text="Blender only (client_kind blender), required there.",
    )
    unreal_version = ExactStringField(
        UNREAL_BUILD_RE, UNREAL_BUILD_MESSAGE, max_length=UNREAL_BUILD_MAX_CHARS, required=False,
        help_text="Unreal only (client_kind unreal), required there.",
    )

    def to_internal_value(self, data):
        if isinstance(data, Mapping):
            kind = data.get('client_kind')
            allowed = REDEEM_KEYS.get(kind) if isinstance(kind, str) else None
            message = _unknown_keys_message(data, allowed) if allowed is not None else None
            if message:
                raise serializers.ValidationError({'detail': message})
            # The kind's own editor-version key is required (``self.fields`` is this instance's copy).
            host_key = HOST_VERSION_KEYS.get(kind) if isinstance(kind, str) else None
            if host_key is not None:
                self.fields[host_key].required = True
        return super().to_internal_value(data)

    def validate_code(self, value):
        if not isinstance(self.initial_data.get('code'), str):
            raise serializers.ValidationError("Enter the 8-character code.")
        try:
            return normalize_code(value)
        except ValueError:
            raise serializers.ValidationError("Enter the 8-character code.") from None

    def validate(self, attrs):
        attrs['host_version'] = attrs.pop(HOST_VERSION_KEYS[attrs['client_kind']])
        return attrs


class PairingRedeemResponseSerializer(serializers.Serializer):
    """201 answer of ``POST /api/client-pairing/redeem/``; the token is shown only here."""

    token = serializers.CharField()
    token_id = serializers.IntegerField()
    name = serializers.CharField()
    username = serializers.CharField()
    addon_version = serializers.CharField()


class ClientTokenSerializer(serializers.ModelSerializer):
    """A connected computer in ``GET /api/client-tokens/`` (BA-MGR-7)."""

    username = serializers.CharField(source='user.username', read_only=True)

    class Meta:
        model = ClientToken
        fields = [
            'id', 'name', 'client_kind', 'username', 'key_prefix', 'client_version', 'host_version',
            'created_at', 'last_used_at', 'last_used_ip',
        ]
        read_only_fields = fields


class ClientTokenMeSerializer(serializers.Serializer):
    """``GET /api/client-tokens/me/`` (BA-MGR-8)."""

    token_id = serializers.IntegerField()
    name = serializers.CharField()
    username = serializers.CharField()
    addon_version = serializers.CharField()


class DetailSerializer(serializers.Serializer):
    """A ``{"detail": "..."}`` body of a 4xx or 5xx answer."""

    detail = serializers.CharField()

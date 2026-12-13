# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
DRF serializers for ``POST /api/enroll/``.

The request carries a key proof, never the enrollment key (setup-rebuild
FR-WK-8; proof v2, WM-ID-2): ``{"hostname", "nonce", "proof", "machine_id",
"name", "issued_at"}`` plus ``name_request_seq`` and ``token_proof`` when the
worker has them.  Every field is a shape
check that answers 400 on a mismatch before any key material is touched:
only a ``str`` that matches its pattern in full passes, so non-ASCII
text, numbers, surrounding whitespace and a trailing newline are all
refused (never a 500).

The response serializers below only document the signed envelope in the
OpenAPI schema; the view builds the envelope itself.
"""

import re
from collections.abc import Mapping

from django.core.validators import RegexValidator
from rest_framework import serializers

from .constants_worker import WorkerApproval
from shared.worker_identity import UUID_RE, seq_is_valid
from shared.worker_names import is_clean_name

# Hostname: 1-253 characters of ASCII letters, digits, ``.``, ``_``, ``-``.
HOSTNAME_RE = re.compile(r"[A-Za-z0-9._-]{1,253}")

# Nonce: 16 random bytes as exactly 32 lowercase hex characters.
NONCE_RE = re.compile(r"[0-9a-f]{32}")

# Proof: an HMAC-SHA256 hex digest, exactly 64 lowercase hex characters.
PROOF_RE = re.compile(r"[0-9a-f]{64}")

# Largest request seq / timestamp: a signed 64-bit integer (WM-NM-6).
MAX_INT = 2 ** 63 - 1

# The field an older worker still sends.  A body that carries it is
# refused with 400 so that worker gets a clear message.
LEGACY_KEY_FIELD = "enrollment_key"
LEGACY_KEY_DETAIL = (
    "This manager no longer accepts the enrollment key in the request; "
    "the worker must send a key proof. Update the worker."
)


def read_token_proof(data):
    """Return the body's ``token_proof`` when it has the proof's shape, else ``None``.

    The enrollment view keeps no DRF authentication, so the token proof is
    read by hand; a missing or badly shaped one is "no token proof" and never
    an error (WM-ID-3).
    """
    value = data.get("token_proof") if isinstance(data, Mapping) else None
    if isinstance(value, str) and PROOF_RE.fullmatch(value):
        return value
    return None


def carries_legacy_key(data) -> bool:
    """Return ``True`` when the request body still has ``enrollment_key``."""
    return isinstance(data, Mapping) and LEGACY_KEY_FIELD in data


class ExactStringField(serializers.CharField):
    """A string field that accepts only a ``str`` matching *pattern* in full.

    Unlike ``CharField`` it neither converts numbers to text nor trims
    whitespace: the value the proof was computed over must be the value
    the view uses.

    The check itself lives in ``to_internal_value``.  The anchored
    ``RegexValidator`` built from the same pattern only puts ``pattern``
    into the OpenAPI schema (drf-spectacular turns ``\\A``/``\\Z`` into
    ``^``/``$``); it runs after ``to_internal_value`` and so can never
    fail on its own.
    """

    def __init__(self, pattern, message, **kwargs):
        kwargs.setdefault("trim_whitespace", False)
        kwargs["validators"] = [
            *kwargs.get("validators", ()),
            RegexValidator(rf"\A(?:{pattern.pattern})\Z", message=message),
        ]
        super().__init__(**kwargs)
        self._pattern = pattern
        self._message = message

    def to_internal_value(self, data):
        if not isinstance(data, str) or not self._pattern.fullmatch(data):
            raise serializers.ValidationError(self._message)
        return data


class RequestedNameField(serializers.CharField):
    """The requested worker name: ``""`` (none) or a name that is already clean by WM-NM-3.

    The proof is computed over the value as sent, so a name the rule would
    still change (extra spaces) is refused rather than cleaned.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault("allow_blank", True)
        kwargs.setdefault("trim_whitespace", False)
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        if not isinstance(data, str) or (data != "" and not is_clean_name(data)):
            raise serializers.ValidationError("Invalid worker name.")
        return data


class OptionalProofField(serializers.CharField):
    """The ``token_proof`` field for the schema: a badly shaped value is dropped, never an error (WM-ID-3)."""

    def __init__(self, **kwargs):
        kwargs.setdefault("allow_blank", True)  # "" is no token proof, like any bad shape
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        return data if isinstance(data, str) and PROOF_RE.fullmatch(data) else None


class StrictIntField(serializers.IntegerField):
    """A JSON integer from 1 to 2^63 - 1: not a boolean, string or float (WM-NM-6, WM-ID-2).

    DRF's ``IntegerField`` would take ``"5"`` and ``5.0``; the proof line is
    built from this value, so the text the worker signed must be the text
    the manager signs.
    """

    default_error_messages = {"invalid": "A whole number is required."}

    def __init__(self, **kwargs):
        kwargs.setdefault("min_value", 1)
        kwargs.setdefault("max_value", MAX_INT)
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        if not seq_is_valid(data):
            self.fail("invalid")
        return data


class EnrollmentRequestSerializer(serializers.Serializer):
    """Request body for ``POST /api/enroll/``."""

    hostname = ExactStringField(
        HOSTNAME_RE, "Invalid hostname.", min_length=1, max_length=253,
        help_text="1-253 characters of A-Z, a-z, 0-9, '.', '_' and '-'.",
    )
    nonce = ExactStringField(
        NONCE_RE, "Invalid nonce format.", min_length=32, max_length=32,
        help_text="16 random bytes as 32 lowercase hex characters.",
    )
    proof = ExactStringField(
        PROOF_RE, "Invalid proof format.", min_length=64, max_length=64,
        help_text=(
            "Lowercase hex HMAC-SHA256 of the six proof lines (nonce, "
            "hostname, machine_id, name, issued_at, name_request_seq) under "
            "the proof subkey of the enrollment key (proof v2)."
        ),
    )
    machine_id = ExactStringField(
        UUID_RE, "Invalid machine_id.", min_length=36, max_length=36,
        help_text="The worker's machine id: a canonical lowercase hyphenated UUID.",
    )
    name = RequestedNameField(
        max_length=63,
        help_text="The requested worker name (1-63 characters of A-Z, a-z, 0-9, space and . _ ( ) -), or ''.",
    )
    name_request_seq = StrictIntField(
        required=False, help_text="The name request's sequence number (a JSON integer), absent when none.",
    )
    issued_at = StrictIntField(help_text="UTC seconds when the worker made the request (a JSON integer).")
    token_proof = OptionalProofField(
        required=False, allow_null=True, trim_whitespace=False,
        help_text=(
            "Sent only when the worker holds a token: 64 lowercase hex characters (WM-ID-3). "
            "A value of another shape counts as no token proof."
        ),
    )


class EnrollmentPayloadSerializer(serializers.Serializer):
    """The signed payload of the enroll answer (schema only)."""

    cert_fingerprint = serializers.CharField()
    manager_id = serializers.CharField()
    nonce = serializers.CharField()
    api_token_nonce = serializers.CharField(
        help_text="AES-GCM nonce: 12 random bytes as 24 lowercase hex.",
    )
    api_token_ct = serializers.CharField(
        help_text=(
            "Standard base64 (padded) AES-GCM ciphertext of the API "
            "token under the token subkey; associated data is "
            "nonce + '\\n' + manager_id."
        ),
    )
    status = serializers.ChoiceField(
        choices=WorkerApproval.choices,
        help_text="Whether an admin accepted the worker: a new worker is 'pending'.",
    )
    worker_uuid = serializers.UUIDField(help_text="The worker record's id on the API.")
    name = serializers.CharField(help_text="The name the worker joined as (WM-NM-3).")
    token_wrapped = serializers.BooleanField(
        help_text=(
            "True when the token is also under the old-token subkey: the "
            "plaintext of the envelope is then inner_nonce hex + inner hex (WM-ID-3)."
        ),
    )


class EnrollmentEnvelopeSerializer(serializers.Serializer):
    """The enroll answer: payload plus its HMAC-SHA256 hex signature."""

    payload = EnrollmentPayloadSerializer()
    signature = serializers.CharField()


class EnrollmentDetailSerializer(serializers.Serializer):
    """A ``{"detail": ...}`` error answer (schema only)."""

    detail = serializers.CharField()


class EnrollmentBadRequestSerializer(serializers.Serializer):
    """The 400 answer (schema only).

    Either a field-error map (each failing field with its messages) or a
    ``{"detail": ...}`` answer for a legacy ``enrollment_key`` body or a
    replayed nonce.
    """

    hostname = serializers.ListField(child=serializers.CharField(), required=False)
    nonce = serializers.ListField(child=serializers.CharField(), required=False)
    proof = serializers.ListField(child=serializers.CharField(), required=False)
    machine_id = serializers.ListField(child=serializers.CharField(), required=False)
    name = serializers.ListField(child=serializers.CharField(), required=False)
    name_request_seq = serializers.ListField(child=serializers.CharField(), required=False)
    issued_at = serializers.ListField(child=serializers.CharField(), required=False)
    token_proof = serializers.ListField(child=serializers.CharField(), required=False)
    non_field_errors = serializers.ListField(child=serializers.CharField(), required=False)
    detail = serializers.CharField(required=False)

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for ``EnrollmentRequestSerializer`` and ``carries_legacy_key``.

The request body is ``{"hostname", "nonce", "proof", "machine_id", "name",
"issued_at"}`` plus ``name_request_seq`` and ``token_proof`` (setup-rebuild
FR-WK-8, WM-ID-2).  Every field is a shape check that refuses anything but a ``str``
matching its pattern in full, so the view never compares a non-ASCII or
re-shaped value.  No view, no DB, no network.
"""

import pytest

from workers.serializers_enrollment import (
    EnrollmentRequestSerializer,
    carries_legacy_key,
    read_token_proof,
)

VALID_HOSTNAME = "worker-01.example.com"
VALID_NONCE = "00112233445566778899aabbccddeeff"
VALID_PROOF = "0123456789abcdef" * 4
VALID_MACHINE_ID = "8f14e45f-ceea-4672-9a2b-7c3d1e0f5a6b"


def _body(**overrides):
    base = {"hostname": VALID_HOSTNAME, "nonce": VALID_NONCE, "proof": VALID_PROOF,
            "machine_id": VALID_MACHINE_ID, "name": "", "issued_at": 1767225600}
    base.update(overrides)
    return base


def test_valid_body_passes_unchanged():
    """FR-WK-8: the values the proof covers reach the view exactly as sent."""
    s = EnrollmentRequestSerializer(data=_body())
    assert s.is_valid(), s.errors
    assert s.validated_data == _body()


@pytest.mark.parametrize("missing", ["hostname", "nonce", "proof", "machine_id", "name", "issued_at"])
def test_missing_field_is_required(missing):
    """WM-ID-2: hostname, nonce, proof, machine_id, name and issued_at are all required (no old format)."""
    body = _body()
    del body[missing]
    s = EnrollmentRequestSerializer(data=body)
    assert not s.is_valid()
    assert s.errors[missing][0].code == "required"


@pytest.mark.parametrize("hostname", [".", "-leading-hyphen", "trailing-hyphen-", "under_score.local", "a" * 253])
def test_hostname_pattern_edges_accepted(hostname):
    """FR-WK-8: any 1-253 characters of letters, digits, '.', '_' and '-' (no RFC 1123 label rules)."""
    assert EnrollmentRequestSerializer(data=_body(hostname=hostname)).is_valid()


@pytest.mark.parametrize("field, value", [
    ("hostname", ""),
    ("hostname", "a" * 254),
    ("hostname", "host name"),
    ("hostname", "höst-01"),
    ("hostname", "worker-01\n"),
    ("nonce", VALID_NONCE.upper()),
    ("nonce", VALID_NONCE[:-1]),
    ("nonce", VALID_NONCE + "0"),
    ("nonce", 123456),
    ("proof", VALID_PROOF.upper()),
    ("proof", VALID_PROOF + "0"),
    ("proof", "é" * 64),
    ("machine_id", VALID_MACHINE_ID.upper()),
    ("machine_id", VALID_MACHINE_ID.replace("-", "")),
    ("machine_id", VALID_MACHINE_ID + "\n"),
    ("machine_id", 5),
    ("name", "bad/name"),
    ("name", "  Render 01 "),
    ("name", "Render  01"),
    ("name", "..."),
    ("name", 7),
    ("name", None),
    ("issued_at", True),
    ("issued_at", "1767225600"),
    ("issued_at", 1767225600.0),
    ("issued_at", 0),
    ("issued_at", 2 ** 63),
], ids=[
    "host-empty", "host-254", "host-space", "host-non-ascii", "host-trailing-newline",
    "nonce-uppercase", "nonce-31", "nonce-33", "nonce-int",
    "proof-uppercase", "proof-65", "proof-non-ascii",
    "machine-id-uppercase", "machine-id-no-hyphens", "machine-id-newline", "machine-id-int",
    "name-slash", "name-untrimmed", "name-double-space", "name-dots-only", "name-int", "name-null",
    "issued-bool", "issued-string", "issued-float", "issued-zero", "issued-over-int64",
])
def test_bad_shapes_are_refused(field, value):
    """FR-WK-8: non-ASCII, uppercase hex, wrong lengths, a trailing newline and a number are refused."""
    s = EnrollmentRequestSerializer(data=_body(**{field: value}))
    assert not s.is_valid()
    assert set(s.errors) == {field}


@pytest.mark.parametrize("name", ["", "Render 01", "a" * 63])
def test_name_is_empty_or_already_clean_and_is_kept_as_sent(name):
    """WM-ID-2: the name the proof covers reaches the view exactly as sent."""
    s = EnrollmentRequestSerializer(data=_body(name=name))
    assert s.is_valid(), s.errors
    assert s.validated_data["name"] == name


@pytest.mark.parametrize("seq", [1, 2 ** 63 - 1])
def test_name_request_seq_is_a_strict_json_integer(seq):
    """WM-NM-6: a request seq from 1 to 2^63 - 1 is accepted as sent."""
    s = EnrollmentRequestSerializer(data=_body(name="Render 01", name_request_seq=seq))
    assert s.is_valid(), s.errors
    assert s.validated_data["name_request_seq"] == seq


@pytest.mark.parametrize("seq", [True, False, "5", 5.0, 0, -1, 2 ** 63, None, [1]],
                         ids=["true", "false", "string", "float", "zero", "negative", "over-int64", "null", "list"])
def test_name_request_seq_refuses_anything_but_a_json_integer_in_range(seq):
    """WM-NM-6: booleans, strings and floats (which DRF's IntegerField would take) are refused."""
    s = EnrollmentRequestSerializer(data=_body(name="Render 01", name_request_seq=seq))
    assert not s.is_valid()
    assert set(s.errors) == {"name_request_seq"}


@pytest.mark.parametrize("value, expected", [
    (VALID_PROOF, VALID_PROOF),
    ("", None),
    (VALID_PROOF.upper(), None),
    (VALID_PROOF + "0", None),
    (VALID_PROOF + "\n", None),
    (5, None),
    (None, None),
    ([VALID_PROOF], None),
], ids=["valid", "empty", "uppercase", "long", "newline", "int", "null", "list"])
def test_token_proof_is_read_by_hand_and_a_bad_shape_is_no_token_proof(value, expected):
    """WM-ID-3: a badly shaped token_proof is "no token proof", never an error."""
    assert read_token_proof({"token_proof": value}) == expected
    assert EnrollmentRequestSerializer(data=_body(token_proof=value)).is_valid()  # never a 400


def test_token_proof_reads_nothing_from_a_body_that_is_not_a_mapping():
    """WM-ID-3: a non-object body has no token proof."""
    assert read_token_proof(["token_proof"]) is None
    assert read_token_proof({}) is None


@pytest.mark.parametrize("data, expected", [
    ({"enrollment_key": "4F9XK2PBQ7M3N8RT", "hostname": "h", "nonce": "n"}, True),
    (_body(), False),
    (["enrollment_key"], False),
], ids=["old-body", "new-body", "not-a-mapping"])
def test_carries_legacy_key(data, expected):
    """FR-WK-8: a body that still has enrollment_key is recognised; a non-mapping body is not."""
    assert carries_legacy_key(data) is expected

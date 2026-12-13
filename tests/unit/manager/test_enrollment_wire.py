# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for the manager side of the enroll wire format (WM-ID-2, WM-ID-3).

The pinned vectors below are the ones both sides pin (the worker's own tests
carry the same values), computed once with plain ``hashlib``/``hmac``:
``blake2b(key, person=b"sethlans-proof-2"|b"sethlans-token-1"|b"sethlans-retok-1",
digest_size=32)``, ``HMAC-SHA256(proof_subkey, six lines)`` and
``HMAC-SHA256(SHA-256(token), b"sethlans-token-proof" + a newline + the same lines)``.
A change on either side fails here.  Pure functions: no database, no network.
"""

import base64
import json
import re

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from workers import enrollment_key as key_module
from workers.services.enrollment_envelope import build_envelope, encrypt_token, sign_payload

KEY = "0123456789ABCDEF"
TOKEN = "0123456789abcdef0123456789abcdef01234567"
NONCE = "00112233445566778899aabbccddeeff"
HOSTNAME = "render-01"
MACHINE_ID = "8f14e45f-ceea-4672-9a2b-7c3d1e0f5a6b"
ISSUED_AT = 1767225600
RETOK_SUBKEY_HEX = "a105bb365fc49f4a002ffbc30761be1925acdc122f9756ef0ae0b6623247a23b"
PROOF_A = "e951ab94f1cb67e54cd0b51bfcf25c8f1a35a5445527cc2682f7cc7ee7e97030"
PROOF_B = "f3533604afe37c5584c003f314d715a4f732c60957c1162835bc628d95995c82"
TOKEN_PROOF_A = "106c403f0f59443ea048b576ab5005400dfd470345e24dcaa4ece1e9b2a049a6"
TOKEN_PROOF_B = "740aa86a7e540946f616bf3d97cb1fd33a8f384b12a153382481067df798061c"

MANAGER_ID = "00000000-0000-0000-0000-000000000042"
FINGERPRINT = "ab" * 32
WORKER_UUID = "00000000-0000-4000-8000-000000000001"

FIELDS_A = {"nonce": NONCE, "hostname": HOSTNAME, "machine_id": MACHINE_ID, "name": "Render 01",
            "issued_at": ISSUED_AT, "name_request_seq": 3}
FIELDS_B = {**FIELDS_A, "name": "", "name_request_seq": None}


def _message(fields):
    return key_module.proof_message(*fields.values())


def test_message_is_six_lines_with_an_empty_seq_when_none():
    """WM-ID-2: nonce, hostname, machine_id, name, issued_at, seq joined by newlines; no seq is an empty line."""
    assert _message(FIELDS_A) == "\n".join([NONCE, HOSTNAME, MACHINE_ID, "Render 01", str(ISSUED_AT), "3"]).encode()
    assert _message(FIELDS_B) == "\n".join([NONCE, HOSTNAME, MACHINE_ID, "", str(ISSUED_AT), ""]).encode()


@pytest.mark.parametrize("fields, proof, token_proof", [
    (FIELDS_A, PROOF_A, TOKEN_PROOF_A),
    (FIELDS_B, PROOF_B, TOKEN_PROOF_B),
], ids=["with_name_and_seq", "no_name_no_seq"])
def test_proof_and_token_proof_vectors_are_pinned(fields, proof, token_proof):
    """WM-ID-2 / WM-ID-3: the vectors both sides pin, for the key proof and the token proof."""
    message = _message(fields)
    assert key_module.compute_proof(KEY, message) == proof
    assert key_module.compute_token_proof(TOKEN, message) == token_proof


def test_retok_subkey_vector_is_pinned():
    """WM-ID-3: the old-token subkey is blake2b with its own 16-byte personalization."""
    assert key_module.derive_retok_subkey(TOKEN).hex() == RETOK_SUBKEY_HEX


@pytest.mark.parametrize("change", [
    {"nonce": "ff" * 16}, {"hostname": "render-02"}, {"machine_id": MACHINE_ID.replace("8", "9", 1)},
    {"name": "Render 02"}, {"issued_at": ISSUED_AT + 1}, {"name_request_seq": 4}, {"name_request_seq": None},
], ids=["nonce", "hostname", "machine_id", "name", "issued_at", "seq", "seq_dropped"])
def test_every_proof_line_changes_the_proof(change):
    """WM-ID-2: a relay cannot change any of the six lines without breaking the proof."""
    assert key_module.compute_proof(KEY, _message({**FIELDS_A, **change})) != PROOF_A


def test_proof_v1_is_gone():
    """WM-ID-2: no old format; the personalization is the v2 literal and the proof takes a message, not (nonce, hostname)."""
    assert key_module.PROOF_PERSONALIZATION == b"sethlans-proof-2"
    with pytest.raises(TypeError):
        key_module.compute_proof(KEY, NONCE, HOSTNAME)


def test_wrap_token_opens_only_under_the_old_token():
    """WM-ID-3: the new token is AES-GCM under the old token's subkey, as inner nonce hex + ciphertext hex."""
    new_token = "f" * 40
    wrapped = key_module.wrap_token(TOKEN, new_token, NONCE, MANAGER_ID)
    assert re.fullmatch(r"[0-9a-f]+", wrapped) and new_token not in wrapped
    inner_nonce, inner = bytes.fromhex(wrapped[:24]), bytes.fromhex(wrapped[24:])
    aad = (NONCE + "\n" + MANAGER_ID).encode()
    assert AESGCM(bytes.fromhex(RETOK_SUBKEY_HEX)).decrypt(inner_nonce, inner, aad) == new_token.encode()
    assert key_module.wrap_token(TOKEN, new_token, NONCE, MANAGER_ID) != wrapped  # a fresh nonce each time


@pytest.mark.parametrize("other_nonce, other_manager", [("ff" * 16, MANAGER_ID), (NONCE, "another-manager")],
                         ids=["other_request", "other_manager"])
def test_wrapped_token_is_bound_to_the_request_and_the_manager(other_nonce, other_manager):
    """WM-ID-3: the inner AES-GCM's associated data is request nonce + newline + manager id."""
    wrapped = key_module.wrap_token(TOKEN, "f" * 40, NONCE, MANAGER_ID)
    inner_nonce, inner = bytes.fromhex(wrapped[:24]), bytes.fromhex(wrapped[24:])
    aad = (other_nonce + "\n" + other_manager).encode()
    with pytest.raises(InvalidTag):
        AESGCM(bytes.fromhex(RETOK_SUBKEY_HEX)).decrypt(inner_nonce, inner, aad)


def _decrypt(envelope):
    payload = envelope["payload"]
    plain = AESGCM(key_module.derive_token_subkey(KEY)).decrypt(
        bytes.fromhex(payload["api_token_nonce"]), base64.b64decode(payload["api_token_ct"], validate=True),
        (payload["nonce"] + "\n" + payload["manager_id"]).encode(),
    )
    return plain.decode("ascii")


def test_reply_has_no_clear_token_and_signs_every_key():
    """WM-ENR-2 / WM-ID-3: only the nonce and ciphertext carry the token; status, uuid, name, token_wrapped are signed."""
    envelope = build_envelope(KEY, TOKEN, NONCE, MANAGER_ID, FINGERPRINT, "pending", WORKER_UUID, "worker-1")
    payload = envelope["payload"]
    assert set(payload) == {
        "api_token_ct", "api_token_nonce", "cert_fingerprint", "manager_id", "nonce",
        "status", "worker_uuid", "name", "token_wrapped",
    }
    assert payload["token_wrapped"] is False
    assert TOKEN not in json.dumps(envelope)
    assert re.fullmatch(r"[0-9a-f]{24}", payload["api_token_nonce"])
    assert _decrypt(envelope) == TOKEN
    assert envelope["signature"] == sign_payload(payload, key_module.derive_signing_subkey(KEY))


def test_wrapped_token_travels_inside_the_key_envelope_and_the_flag_is_signed():
    """WM-ID-3: the envelope encrypts the wrapped string in place of the token and signs ``token_wrapped: true``."""
    wrapped = key_module.wrap_token(TOKEN, "f" * 40, NONCE, MANAGER_ID)
    envelope = build_envelope(
        KEY, wrapped, NONCE, MANAGER_ID, FINGERPRINT, "accepted", WORKER_UUID, "worker-1", token_wrapped=True,
    )
    assert envelope["payload"]["token_wrapped"] is True
    assert _decrypt(envelope) == wrapped
    flipped = {**envelope["payload"], "token_wrapped": False}
    assert sign_payload(flipped, key_module.derive_signing_subkey(KEY)) != envelope["signature"]


def test_encrypt_token_returns_nonce_hex_and_base64_ciphertext():
    """FR-WK-8: ``encrypt_token`` returns the AES-GCM nonce (24 hex) and the base64 ciphertext."""
    token_nonce, token_ct = encrypt_token(KEY, TOKEN, NONCE, MANAGER_ID)
    assert re.fullmatch(r"[0-9a-f]{24}", token_nonce)
    assert base64.b64encode(base64.b64decode(token_ct, validate=True)).decode() == token_ct

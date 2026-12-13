# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Check and open the manager's signed enroll answer (setup-rebuild FR-WK-8).

Order, each step only after the one before it passed:
  1. Envelope shape: exactly ``{payload, signature}``, the payload exactly
     ``{api_token_ct, api_token_nonce, cert_fingerprint, manager_id, nonce}``,
     plus an optional signed ``status`` (worker approval, FR-WK-5).
  2. The envelope HMAC (``derive_signing_subkey`` over canonical JSON).
  3. The echoed nonce equals the one sent.
  4. The signed ``cert_fingerprint`` equals the SHA-256 fingerprint of the
     certificate seen on the enroll connection (relay check).
  5. AES-GCM decryption of the API token under ``derive_token_subkey`` with
     ``nonce + "\\n" + manager_id`` as associated data.
  6. A worker that sent a ``token_proof`` (WM-ID-3) and gets ``token_wrapped``
     true needs the decrypted text to open under the old token's
     ``derive_retok_subkey`` (the real token is inside) and the signed
     ``worker_uuid`` to be the one it stores; otherwise it refuses the
     answer: nothing is returned, so nothing is saved. With ``token_wrapped``
     false the manager did not recognise the token: the answer is a first
     enrollment (the result carries ``token_unrecognised``) and its uuid is
     taken even when it differs.

Any failure raises an :class:`~.enrollment_errors.EnrollmentError`
subclass, and the caller stores nothing. Nothing here logs or puts into an
error message the key, the token or its ciphertext.
"""

import base64
import hashlib
import hmac
import json
import re
from typing import Dict, Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from shared.worker_identity import is_canonical_uuid
from shared.worker_names import is_clean_name
from sethlans_worker_agent.enrollment_errors import (
    CertificateMismatchError,
    EnrollmentError,
    HmacMismatchError,
    MalformedResponseError,
    NonceMismatchError,
    TokenDecryptError,
    WorkerIdentityMismatchError,
)
from sethlans_worker_agent.enrollment_key import (
    derive_retok_subkey,
    derive_signing_subkey,
    derive_token_subkey,
)

SUPPORTED_PAYLOAD_KEYS = frozenset(
    {"api_token_ct", "api_token_nonce", "cert_fingerprint", "manager_id", "nonce"}
)
# Passed through when the manager sends them: ``status`` (FR-WK-5), ``worker_uuid`` and ``name`` (WM-ENR-2).
# ``token_wrapped`` (WM-ID-3) is signed too; absent counts as false.
OPTIONAL_PAYLOAD_KEYS = frozenset({"status", "worker_uuid", "name", "token_wrapped"})
SUPPORTED_ENVELOPE_KEYS = frozenset({"payload", "signature"})

CERT_MISMATCH_MESSAGE = (
    "certificate does not match the manager's signed fingerprint (possible relay)"
)
CERT_UNREADABLE_MESSAGE = (
    "The certificate the manager presented on the enroll connection could "
    "not be read, so it cannot be checked against the signed fingerprint."
)

_FINGERPRINT_RE = re.compile(r"[0-9a-f]{64}")   # manager's get_cert_fingerprint: lowercase hex SHA-256
_TOKEN_NONCE_RE = re.compile(r"[0-9a-f]{24}")   # 12-byte AES-GCM nonce
_TOKEN_RE = re.compile(r"[\x21-\x7e]{1,512}")   # visible ASCII: sent in an Authorization header
_STATUS_RE = re.compile(r"[a-z_]{1,32}")
_WRAPPED_RE = re.compile(r"[0-9a-f]{24}(?:[0-9a-f]{2}){17,}")  # 12-byte nonce, then ciphertext and 16-byte tag


def canonical_json(payload: dict) -> bytes:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")


def verify_hmac(payload: dict, signature: str, signing_key: bytes) -> bool:
    expected = hmac.new(
        signing_key, canonical_json(payload), hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


def validate_envelope(envelope) -> dict:
    """Return ``envelope`` when its shape is right; else raise :class:`MalformedResponseError`."""
    if not isinstance(envelope, dict):
        raise MalformedResponseError("Response was not a JSON object.")
    if set(envelope.keys()) != SUPPORTED_ENVELOPE_KEYS:
        raise MalformedResponseError("Unexpected response fields.")
    payload = envelope["payload"]
    if not isinstance(payload, dict):
        raise MalformedResponseError("Payload must be an object.")
    if not SUPPORTED_PAYLOAD_KEYS <= set(payload.keys()) <= SUPPORTED_PAYLOAD_KEYS | OPTIONAL_PAYLOAD_KEYS:
        raise MalformedResponseError("Payload keys invalid.")
    signature = envelope["signature"]
    if not isinstance(signature, str) or not signature.isascii():
        raise MalformedResponseError("Signature must be an ASCII string.")
    return envelope


def _check_certificate(payload: dict, observed_fingerprint: Optional[str]) -> str:
    """Return the signed fingerprint when it is the one seen on the enroll connection."""
    signed = payload["cert_fingerprint"]
    if not isinstance(signed, str) or not _FINGERPRINT_RE.fullmatch(signed):
        raise MalformedResponseError("Signed certificate fingerprint has the wrong format.")
    if not observed_fingerprint:
        raise EnrollmentError(CERT_UNREADABLE_MESSAGE)
    if not hmac.compare_digest(signed, observed_fingerprint):
        raise CertificateMismatchError(CERT_MISMATCH_MESSAGE)
    return signed


def _token_parts(payload: dict):
    """``(nonce_bytes, ciphertext_bytes, manager_id)`` from the payload, shapes checked."""
    manager_id = payload["manager_id"]
    if not isinstance(manager_id, str) or not manager_id:
        raise MalformedResponseError("Manager id must be a non-empty string.")
    token_nonce = payload["api_token_nonce"]
    if not isinstance(token_nonce, str) or not _TOKEN_NONCE_RE.fullmatch(token_nonce):
        raise MalformedResponseError("Token nonce must be 24 lowercase hex characters.")
    ciphertext = payload["api_token_ct"]
    if not isinstance(ciphertext, str):
        raise MalformedResponseError("Token ciphertext must be a string.")
    try:
        ct_bytes = base64.b64decode(ciphertext, validate=True)
    except ValueError as e:  # binascii.Error, or non-ASCII text
        raise MalformedResponseError("Token ciphertext is not valid base64.") from e
    return bytes.fromhex(token_nonce), ct_bytes, manager_id


def _decrypt_token(payload: dict, normalized_key: str, nonce: str, wrapped: bool = False) -> str:
    token_nonce, ct_bytes, manager_id = _token_parts(payload)
    aad = (nonce + "\n" + manager_id).encode("utf-8")
    try:
        plain = AESGCM(derive_token_subkey(normalized_key)).decrypt(token_nonce, ct_bytes, aad)
    except InvalidTag as e:
        raise TokenDecryptError("The API token in the manager's answer could not be decrypted.") from e
    try:
        token = plain.decode("ascii")
    except UnicodeDecodeError as e:
        raise TokenDecryptError("The decrypted API token is not ASCII text.") from e
    if not wrapped and not _TOKEN_RE.fullmatch(token):
        raise TokenDecryptError("The decrypted API token has the wrong format.")
    return token


def _status(value) -> Optional[str]:
    """The signed ``status`` (FR-WK-5): ``None`` or a short lowercase word."""
    if value is None or (isinstance(value, str) and _STATUS_RE.fullmatch(value)):
        return value
    raise MalformedResponseError("Status must be null or a short lowercase word.")


def _worker_uuid(value) -> str:
    """The signed ``worker_uuid`` (WM-ENR-2, security M6): a canonical lowercase UUID, full match."""
    if is_canonical_uuid(value):
        return value
    raise MalformedResponseError("Worker uuid must be a canonical lowercase UUID.")


def _name(value) -> str:
    """The signed worker ``name`` (WM-ENR-2, WM-NM-3): 1-63 of ``[A-Za-z0-9 ._()-]``."""
    if is_clean_name(value):
        return value
    raise MalformedResponseError("Worker name has the wrong format.")


def _unwrap_token(text: str, old_token: str, nonce: str, manager_id: str) -> str:
    """The new token inside the old-token layer: ``text`` is ``inner_nonce.hex() + inner.hex()`` (WM-ID-3).

    Associated data is ``nonce + "\n" + manager_id``, as for the outer layer: the layer belongs to this request."""
    if _WRAPPED_RE.fullmatch(text) is None:
        raise TokenDecryptError("The API token in the manager's answer is not under the old-token key.")
    raw = bytes.fromhex(text)
    try:
        plain = AESGCM(derive_retok_subkey(old_token)).decrypt(
            raw[:12], raw[12:], (nonce + "\n" + manager_id).encode("utf-8"))
        token = plain.decode("ascii")
    except (InvalidTag, UnicodeDecodeError) as e:
        raise TokenDecryptError("The API token in the manager's answer could not be opened with the old token.") from e
    if not _TOKEN_RE.fullmatch(token):
        raise TokenDecryptError("The decrypted API token has the wrong format.")
    return token


def _is_wrapped(payload: dict, old_token: Optional[str]) -> bool:
    """Whether the token is under the old-token key (WM-ID-3); a wrapped answer to a worker with no proof is refused."""
    wrapped = payload.get("token_wrapped", False)
    if not isinstance(wrapped, bool):
        raise MalformedResponseError("token_wrapped must be true or false.")
    if wrapped and old_token is None:
        raise MalformedResponseError("The answer wraps the token for a worker that sent no token proof.")
    return wrapped


def _check_uuid(payload: dict, stored_uuid: Optional[str]) -> None:
    """A wrapped answer must name the worker this install stores (when it stores one)."""
    if stored_uuid is not None and payload.get("worker_uuid") != stored_uuid:
        raise WorkerIdentityMismatchError(
            "The manager's answer names a different worker than this one; refused, nothing was saved."
        )


def open_reply(
    envelope: dict, normalized_key: str, nonce: str, observed_fingerprint: Optional[str],
    old_token: Optional[str] = None, stored_uuid: Optional[str] = None,
) -> Dict[str, str]:
    """Check a shape-validated envelope and return ``{api_token, cert_fingerprint, manager_id}``.

    With a ``status`` in the payload the answer carries it too (FR-WK-5), and likewise
    ``worker_uuid`` and ``name`` (WM-ENR-2).

    ``observed_fingerprint`` is the SHA-256 fingerprint of the certificate
    seen on the enroll connection (``None`` when it could not be read).
    ``old_token`` is the token this worker sent a ``token_proof`` for (``None``:
    none was sent) and ``stored_uuid`` the worker uuid it stores (``None``: none).
    """
    payload = envelope["payload"]
    if not verify_hmac(payload, envelope["signature"], derive_signing_subkey(normalized_key)):
        raise HmacMismatchError("HMAC verification failed.")
    if payload["nonce"] != nonce:
        raise NonceMismatchError("Response nonce did not match request.")
    fingerprint = _check_certificate(payload, observed_fingerprint)
    if "worker_uuid" in payload:
        _worker_uuid(payload["worker_uuid"])  # shape first: the identity check compares only a valid uuid
    wrapped = _is_wrapped(payload, old_token)
    if wrapped:
        _check_uuid(payload, stored_uuid)
    token = _decrypt_token(payload, normalized_key, nonce, wrapped=wrapped)
    if wrapped:
        token = _unwrap_token(token, old_token, nonce, payload["manager_id"])
    result = {
        "api_token": token,
        "cert_fingerprint": fingerprint,
        "manager_id": payload["manager_id"],
    }
    if old_token is not None and not wrapped:
        result["token_unrecognised"] = True  # the manager did not know the token: a first enrollment
    if "status" in payload:
        result["status"] = _status(payload["status"])
    if "worker_uuid" in payload:
        result["worker_uuid"] = payload["worker_uuid"]
    if "name" in payload:
        result["name"] = _name(payload["name"])
    return result

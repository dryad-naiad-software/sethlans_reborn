# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Enrollment key generation, normalisation, subkey derivation (envelope
signing, key proof, token encryption), and rotation helpers.

The canonical form of an enrollment key is 16 Crockford base32 characters
(no hyphens, uppercase).  The display form is hyphenated in four groups
of four for human readability.  ``I``, ``L``, ``O`` and ``U`` are rejected
outright, not substituted — silent substitution would split the codepath
between manager and worker and produce HMAC failures on otherwise-valid
keys.

A worker-side copy of ``normalize()`` and the ``derive_*_subkey()``
functions lives in ``worker/sethlans_worker_agent/enrollment_key.py``.
The key itself never travels: the worker sends a proof made with
``derive_proof_subkey()`` (setup-rebuild FR-WK-8, proof v2: WM-ID-2).  Both sides MUST
produce byte-identical output for the same input — the shared test vector
in ``tests/unit/manager/test_enrollment_key.py`` pins this.
"""

import hashlib
import hmac
import re
import secrets
import threading

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# Crockford base32 omits ``I``, ``L``, ``O`` and ``U`` from the standard
# base32 alphabet: the first three are visually ambiguous with ``1`` and
# ``0`` and the last is excluded to avoid accidentally spelling profanity.
CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # 32 chars
KEY_LENGTH = 16
CANONICAL_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{16}$")

# Personalisation bytes for the HMAC signing subkey.  Any future protocol
# change that affects the canonical form of the signed payload MUST bump
# the suffix so a mismatched pair fails HMAC verification.
#
# NOTE: ``hashlib.blake2b`` caps the personalisation parameter at 16
# bytes.  The spec originally wrote ``b"sethlans-enroll-v1"`` which is
# 18 bytes and raises ``ValueError`` when passed to ``blake2b(person=)``.
# The canonical form used by both manager and worker is the 16-byte
# literal below.  Both files MUST use the same literal — no slice, no
# indirection.  A shared test vector pins the value (AC-44).
HMAC_PERSONALIZATION = b"sethlans-enroll-"  # exactly 16 bytes

# Personalisation bytes for the two further subkeys of the key proof
# (setup-rebuild FR-WK-8).  Each is exactly 16 bytes and differs from
# ``HMAC_PERSONALIZATION``, so the proof key, the token key and the
# envelope-signing key are three independent keys.  The worker-side copy
# MUST use the same literals.
PROOF_PERSONALIZATION = b"sethlans-proof-2"  # exactly 16 bytes (proof v2, WM-ID-2)
TOKEN_PERSONALIZATION = b"sethlans-token-1"  # exactly 16 bytes
# The subkey that wraps a new token under the worker's old token (WM-ID-3).
RETOK_PERSONALIZATION = b"sethlans-retok-1"  # exactly 16 bytes
# Prefix of the token proof's message (WM-ID-3).
TOKEN_PROOF_PREFIX = b"sethlans-token-proof\n"
RETOK_NONCE_BYTES = 12

# Lock held only around ``rotate()``'s read-modify-write; pure reads via
# ``load_current()`` are not locked — SQLite row-level locking is
# sufficient for intra-process reads.
_rotate_lock = threading.Lock()


def generate_key() -> str:
    """Return a freshly-generated 16-char Crockford base32 key."""
    return "".join(
        secrets.choice(CROCKFORD_ALPHABET) for _ in range(KEY_LENGTH)
    )


def normalize(key: str) -> str:
    """Return the canonical 16-char form.

    Rules (identical on manager and worker):

    1. Strip whitespace.
    2. Uppercase.
    3. Remove hyphens.
    4. Reject any ``I``/``L``/``O``/``U`` with ``ValueError``.
    5. Final string must match ``^[0-9A-HJKMNP-TV-Z]{16}$``.
    """
    if not isinstance(key, str):
        raise ValueError("Enrollment key must be a string")
    s = key.strip().upper().replace("-", "")
    for ch in ("I", "L", "O", "U"):
        if ch in s:
            raise ValueError(
                "Enrollment key contains ambiguous character: "
                f"{ch} (I/L/O/U not allowed)"
            )
    if not CANONICAL_RE.match(s):
        raise ValueError("Enrollment key format invalid")
    return s


def format_display(canonical: str) -> str:
    """Return the hyphenated 19-char display form.

    Input MUST be the canonical 16-char form — call ``normalize()`` first
    if the source is untrusted.
    """
    return (
        f"{canonical[0:4]}-{canonical[4:8]}-"
        f"{canonical[8:12]}-{canonical[12:16]}"
    )


def derive_signing_subkey(normalized_key: str) -> bytes:
    """Derive a 32-byte HMAC signing subkey via blake2b.

    Must be called with the *normalized* key (16-char canonical form).
    The personalisation bytes pin the derivation to this protocol version
    — changing them invalidates every previously-enrolled token's HMAC.
    """
    return hashlib.blake2b(
        normalized_key.encode("utf-8"),
        person=HMAC_PERSONALIZATION,
        digest_size=32,
    ).digest()


def derive_proof_subkey(normalized_key: str) -> bytes:
    """Derive the 32-byte key of the enrollment key proof via blake2b.

    The worker proves it holds the key with
    ``HMAC-SHA256(derive_proof_subkey(key), proof_message(...))``
    instead of sending the key.  Must be called with the *normalized* key.
    """
    return hashlib.blake2b(
        normalized_key.encode("utf-8"),
        person=PROOF_PERSONALIZATION,
        digest_size=32,
    ).digest()


def derive_token_subkey(normalized_key: str) -> bytes:
    """Derive the 32-byte AES-GCM key that encrypts the API token.

    The enroll answer carries the worker's API token encrypted under this
    key, so only a holder of the enrollment key can read it.  Must be
    called with the *normalized* key.
    """
    return hashlib.blake2b(
        normalized_key.encode("utf-8"),
        person=TOKEN_PERSONALIZATION,
        digest_size=32,
    ).digest()


def derive_retok_subkey(old_token: str) -> bytes:
    """Derive the 32-byte AES-GCM key that wraps a new token under the old one (WM-ID-3)."""
    return hashlib.blake2b(
        old_token.encode("utf-8"), person=RETOK_PERSONALIZATION, digest_size=32,
    ).digest()


def proof_message(
    nonce: str, hostname: str, machine_id: str, name: str, issued_at: int, name_request_seq,
) -> bytes:
    """Return the six proof lines of proof v2 (WM-ID-2) as UTF-8 bytes.

    ``name`` is the body's ``name`` exactly (``""`` when none);
    ``name_request_seq`` is the validated int, or ``None`` for ``""``.
    """
    seq_text = "" if name_request_seq is None else str(name_request_seq)
    return "\n".join(
        [nonce, hostname, machine_id, name, str(issued_at), seq_text],
    ).encode("utf-8")


def compute_proof(normalized_key: str, message: bytes) -> str:
    """Return the 64-char lowercase hex key proof (proof v2) for one enroll request.

    ``hmac.new(derive_proof_subkey(key), message, hashlib.sha256)
    .hexdigest()`` - the same value the worker sends in ``proof``;
    ``message`` comes from :func:`proof_message`.
    """
    return hmac.new(
        derive_proof_subkey(normalized_key), message, hashlib.sha256,
    ).hexdigest()


def compute_token_proof(token: str, message: bytes) -> str:
    """Return the token proof of one enroll request (WM-ID-3): 64 lowercase hex.

    ``HMAC-SHA256(key=SHA-256(token), msg=TOKEN_PROOF_PREFIX + message)``
    with the same ``message`` as the key proof.
    """
    return hmac.new(
        hashlib.sha256(token.encode("utf-8")).digest(),
        TOKEN_PROOF_PREFIX + message,
        hashlib.sha256,
    ).hexdigest()


def wrap_token(old_token: str, new_token: str, request_nonce: str, manager_id: str) -> str:
    """Return ``inner_nonce.hex() + inner.hex()``: *new_token* under the old token's subkey (WM-ID-3).

    The associated data is ``request_nonce + "\n" + manager_id``, so the inner
    ciphertext only opens for this request and this manager.

    The key-derived envelope then encrypts this string in place of the
    token, so a relay of a re-enrollment cannot read the new token.
    """
    inner_nonce = secrets.token_bytes(RETOK_NONCE_BYTES)
    inner = AESGCM(derive_retok_subkey(old_token)).encrypt(
        inner_nonce, new_token.encode("utf-8"), (request_nonce + "\n" + manager_id).encode("utf-8"),
    )
    return inner_nonce.hex() + inner.hex()


def load_current() -> str:
    """Return the current 16-char canonical enrollment key.

    Pure ORM read; no caching — rotation from another process takes
    effect on the next call.
    """
    from .models import ManagerSettings
    return (
        ManagerSettings.objects
        .only("enrollment_key")
        .get(pk=1)
        .enrollment_key
    )


def rotate(new_key: str = None) -> str:
    """Persist a fresh enrollment key and return the display form.

    When ``new_key`` is ``None``, a cryptographically-random key is
    generated via ``generate_key()``.  When ``new_key`` is supplied, it
    is normalised first (raising ``ValueError`` on invalid input) and
    then written verbatim — this path exists for DR/recovery scenarios
    where the admin needs to sync keys across a secondary manager.

    The read-modify-write is serialised with a module-level lock so two
    concurrent calls from the same process can't silently overwrite each
    other.
    """
    from .models import ManagerSettings
    if new_key is None:
        candidate = generate_key()
    else:
        candidate = normalize(new_key)
    with _rotate_lock:
        row = ManagerSettings.objects.get(pk=1)
        row.enrollment_key = candidate
        row.save(
            update_fields=["enrollment_key", "enrollment_key_updated_at"]
        )
    return format_display(candidate)

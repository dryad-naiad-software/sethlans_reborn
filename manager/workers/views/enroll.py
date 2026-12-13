# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
HMAC-bootstrapped worker enrollment endpoint.

``POST /api/enroll/`` is the single authoritative way for a worker to
bootstrap onto the manager.  The legacy ``X-Enrollment-Key`` header path
on ``/api/heartbeat/`` has been removed.

The worker never sends the enrollment key: it sends a key proof (an
HMAC over the six proof v2 lines under ``derive_proof_subkey``), and the
answer carries the API token encrypted under ``derive_token_subkey``
(setup-rebuild FR-WK-8, WM-ID-2).  Matching, the flood limits and the
write live in ``services/worker_enrollment.py``.

The request-processing order in ``enroll_view`` is non-negotiable — see
``development/specs/worker-enrollment.md`` FR-18 for the rationale behind
each step.  Reviewers committed to the ordering specifically to close
the "nonce burned before key validation" and "nonce consumed on
downstream failure" hazards: the proof is checked before the nonce is
recorded, so a bad proof never burns a nonce.
"""

import hmac
import logging
import time

from django.contrib.auth import get_user_model
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from sethlans_manager import runtime_state

from ..enrollment_key import compute_proof, load_current, proof_message, wrap_token
from ..nonce_store import NonceStore
from ..rate_limiter import InMemoryRateLimiter
from ..serializers_enrollment import (
    LEGACY_KEY_DETAIL,
    EnrollmentBadRequestSerializer,
    EnrollmentDetailSerializer,
    EnrollmentEnvelopeSerializer,
    EnrollmentRequestSerializer,
    carries_legacy_key,
    read_token_proof,
)
from ..services.enrollment_envelope import build_envelope
from ..services.machine_ids import hash_machine_id
from ..services.worker_enrollment import EnrollRefused, EnrollRequest, enroll_worker
from ..services.worker_rows import NO_FREE_NAME_DETAIL, NoFreeName
from ._helpers import client_ip

logger = logging.getLogger(__name__)

# Rate limiter dedicated to the enrollment endpoint.  Only key-proof
# failures count against the limit — shape errors and replayed nonces
# do NOT increment it (FR-10, FR-13).
_rate_limiter = InMemoryRateLimiter(max_attempts=5, window_seconds=300)

# ``issued_at`` window (WM-ID-2): at most 300 s old, at most 60 s ahead.
MAX_REQUEST_AGE_SECONDS = 300
MAX_REQUEST_AHEAD_SECONDS = 60

# In-memory nonce store; nonces outlive the ``issued_at`` window (WM-ID-2).
_nonce_store = NonceStore(ttl_seconds=600, max_entries=10_000)


def _readiness_ok() -> bool:
    """Return ``True`` iff ``runtime_state`` has everything we need."""
    return (
        runtime_state.manager_id is not None
        and runtime_state.cert_fingerprint is not None
    )


def _check_proof(message, proof, issued_at, ip):
    """Return (current_key, None) on success or (None, Response) on fail.

    The expected proof is computed from the manager's CURRENT key over the
    proof v2 lines and compared in constant time; then ``issued_at`` must be
    at most 300 s old and at most 60 s ahead of the manager's clock
    (WM-ID-2).  A mismatch counts against the rate limiter and answers 403
    (FR-14).  A failed key load answers 503 - that is a server-misconfiguration
    signal, not a credential issue.  The proof is never logged.
    """
    try:
        current_key = load_current()
    except Exception:
        logger.exception(
            "Enrollment rejected: ManagerSettings row missing or "
            "unreadable",
        )
        return None, Response(
            {"detail": "Enrollment service not ready."},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    expected = compute_proof(current_key, message)
    # Both strings are lowercase hex (the serializer checked ``proof``),
    # so ``compare_digest`` never sees non-ASCII text.
    if not hmac.compare_digest(expected, proof):
        _rate_limiter.record_attempt(ip)
        logger.warning("Enrollment rejected: invalid_key from %s", ip)
        return None, Response(
            {"detail": "Invalid enrollment key."},
            status=status.HTTP_403_FORBIDDEN,
        )
    age = time.time() - issued_at
    if age > MAX_REQUEST_AGE_SECONDS or age < -MAX_REQUEST_AHEAD_SECONDS:
        _rate_limiter.record_attempt(ip)
        logger.warning("Enrollment rejected: stale_request from %s", ip)
        return None, Response(
            {"detail": "The request time is outside the allowed window. Check the worker's clock."},
            status=status.HTTP_403_FORBIDDEN,
        )
    return current_key, None


def _enroll(data, message, ip, token_proof, key):
    """Match and write under the row locks; return (result, None) or (None, Response)."""
    request = EnrollRequest(
        hostname=data["hostname"], machine_hash=hash_machine_id(data["machine_id"]), name=data["name"],
        name_seq=data.get("name_request_seq"), token_proof=token_proof, message=message, ip=ip, key=key,
    )
    try:
        return enroll_worker(get_user_model(), request), None
    except EnrollRefused as refused:
        return None, Response({"detail": refused.detail}, status=refused.status)
    except NoFreeName:
        return None, Response({"detail": NO_FREE_NAME_DETAIL}, status=status.HTTP_409_CONFLICT)
    except Exception:
        logger.exception("Enrollment DB write failed for hostname=%s", data["hostname"])
        return None, Response({"detail": "Enrollment failed."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


def _token_to_send(result, nonce):
    """Return ``(token string, wrapped)``: under the old token's subkey when a valid token proof matched."""
    if result.wrap_under is None:
        return result.token.key, False
    return wrap_token(result.wrap_under, result.token.key, nonce, runtime_state.manager_id), True


def _bad_request(body):
    return Response(body, status=status.HTTP_400_BAD_REQUEST)


@extend_schema(
    tags=["Worker Enrollment"],
    request=EnrollmentRequestSerializer,
    responses={
        200: OpenApiResponse(
            response=EnrollmentEnvelopeSerializer,
            description=(
                "Signed envelope {payload, signature}.  The API token is "
                "AES-GCM encrypted under the token subkey "
                "(api_token_nonce, api_token_ct)."
            ),
        ),
        400: OpenApiResponse(
            response=EnrollmentBadRequestSerializer,
            description=(
                "Shape error (field errors), a body that still carries "
                "enrollment_key, or {\"detail\": \"Replayed nonce.\"}"
            ),
        ),
        403: OpenApiResponse(
            response=EnrollmentDetailSerializer,
            description="Key proof does not match the current key, or the request time is outside the allowed window",
        ),
        409: OpenApiResponse(
            response=EnrollmentDetailSerializer,
            description=(
                "No free worker name (all suffixes taken), or this worker is "
                "already enrolled and sent no valid token proof"
            ),
        ),
        429: OpenApiResponse(
            response=EnrollmentDetailSerializer,
            description="Rate-limited, too many workers waiting for approval, or too many new workers from this address",
        ),
        500: OpenApiResponse(
            response=EnrollmentDetailSerializer,
            description=(
                "{\"detail\": \"Enrollment failed.\"}: the worker, user "
                "or token could not be written"
            ),
        ),
        503: OpenApiResponse(
            response=EnrollmentDetailSerializer,
            description="Enrollment service not ready",
        ),
    },
    description=(
        "HMAC-bootstrapped worker enrollment with a key proof (proof v2): the "
        "worker sends {hostname, nonce, proof, machine_id, name, issued_at} "
        "(and name_request_seq, token_proof when it has them), never the key.  "
        "See development/specs/worker-enrollment.md and "
        "development/specs/setup-rebuild.md FR-WK-8."
    ),
)
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def enroll_view(request):
    """Handle ``POST /api/enroll/`` with the FR-18 ordering."""
    # --- Step 1: rate-limit --------------------------------------
    ip = client_ip(request)
    if _rate_limiter.is_rate_limited(ip):
        return Response(
            {"detail": "Too many enrollment attempts. Try again later."},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    # --- Step 2: shape checks ------------------------------------
    if carries_legacy_key(request.data):
        return _bad_request({"detail": LEGACY_KEY_DETAIL})
    serializer = EnrollmentRequestSerializer(data=request.data)
    if not serializer.is_valid():
        return _bad_request(serializer.errors)
    data = serializer.validated_data
    hostname = data["hostname"]
    nonce = data["nonce"]
    message = proof_message(
        nonce, hostname, data["machine_id"], data["name"], data["issued_at"], data.get("name_request_seq"),
    )

    # --- Step 3: runtime_state readiness check -------------------
    if not _readiness_ok():
        logger.warning(
            "Enrollment rejected: runtime_state_not_ready from %s", ip,
        )
        return Response(
            {"detail": "Enrollment service not ready."},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    # --- Step 4: key proof against the CURRENT key ---------------
    current_key, err = _check_proof(message, data["proof"], data["issued_at"], ip)
    if err is not None:
        return err

    # --- Step 5: nonce check-and-record --------------------------
    if not _nonce_store.check_and_record(nonce):
        return _bad_request({"detail": "Replayed nonce."})

    # --- Step 6: atomic DB work ----------------------------------
    result, err = _enroll(data, message, ip, read_token_proof(request.data), current_key)
    if err is not None:
        return err

    # --- Step 7: encrypt the token, build and sign the payload ---
    worker = result.worker
    token_text, wrapped = _token_to_send(result, nonce)
    envelope = build_envelope(
        current_key,
        token_text,
        nonce,
        runtime_state.manager_id,
        runtime_state.cert_fingerprint,
        status=worker.approval,
        worker_uuid=str(worker.uuid),
        name=worker.name,
        token_wrapped=wrapped,
    )

    # --- Step 8: log success (NEVER log the token, its ciphertext,
    # the proof, the nonce or the full fingerprint) ---------------
    logger.info(
        "Enrollment success hostname=%s ip=%s fingerprint_prefix=%s",
        hostname, ip, runtime_state.cert_fingerprint[:12],
    )

    # --- Step 9: return envelope ---------------------------------
    return Response(envelope)

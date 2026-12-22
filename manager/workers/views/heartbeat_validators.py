# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Validators and sanitizers for the worker heartbeat endpoint.

Extracted from ``heartbeat.py`` to keep that module under the 300-line
cap.  These helpers are pure functions over request payload values —
they have no Django ORM or HTTP coupling and are unit-tested in
``tests/unit/manager/test_heartbeat_helpers.py``.
"""

import ipaddress
import json
import logging
import re

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import URLValidator

from shared.blender_sources import is_platform_id

from ..constants import WorkerStatus

logger = logging.getLogger(__name__)

WORKER_ACCEPTED_STATUSES = {WorkerStatus.IDLE, WorkerStatus.RENDERING}

# ``Worker.os`` is ``CharField(max_length=100)``.
MAX_OS_LENGTH = 100

# Upper bound on the compact-JSON size of a self-reported
# ``available_tools`` payload.  A real worker reports a handful of
# Blender versions and GPU details (a few KB); anything above this is
# ignored (stored as ``{}``) rather than written to the database.
MAX_AVAILABLE_TOOLS_BYTES = 64 * 1024

# The self-reported claim window is a handful of short values.
SCHEDULE_KEYS = ('enabled', 'days', 'start', 'end', 'timezone', 'overrides_idle_detection')
MAX_SCHEDULE_BYTES = 4 * 1024


def _validate_ip_address(raw_value):
    """Return *raw_value* if it is a valid IPv4/IPv6 address, else None."""
    if not isinstance(raw_value, str) or not raw_value:
        return None
    try:
        return str(ipaddress.ip_address(raw_value))
    except ValueError:
        logger.warning(
            "Ignoring invalid ip_address in heartbeat: %r", raw_value[:80],
        )
        return None


def _sanitize_os(raw_value):
    """Return the reported OS string truncated to the column width."""
    if raw_value is None:
        return ''
    return str(raw_value)[:MAX_OS_LENGTH]


def _validate_available_tools(raw_value):
    """Return *raw_value* if it is a dict within the size cap, else ``{}``.

    Non-dict payloads and payloads whose compact JSON encoding exceeds
    ``MAX_AVAILABLE_TOOLS_BYTES`` are ignored and stored as ``{}`` (the
    worker then advertises no tools until it sends a sane payload).
    """
    if not isinstance(raw_value, dict):
        return {}
    try:
        size = len(json.dumps(raw_value, separators=(',', ':')))
    except (TypeError, ValueError):
        return {}
    if size > MAX_AVAILABLE_TOOLS_BYTES:
        logger.warning(
            "Ignoring oversized available_tools payload (%d bytes).", size,
        )
        return {}
    return raw_value


def _is_scalar(value):
    return value is None or isinstance(value, (str, int, float))


def _validate_schedule(raw_value):
    """Return ``(cleaned, None)`` for a reported claim window, or ``(None, reason)`` to ignore it (#222).

    Every value is a scalar (``days`` may also be a list of scalars) and the
    compact JSON is at most ``MAX_SCHEDULE_BYTES``.  Never an error: a
    refused heartbeat would stop ``last_seen``.
    """
    if not isinstance(raw_value, dict):
        return None, "not a dict"
    cleaned = {key: value for key, value in raw_value.items() if key in SCHEDULE_KEYS}
    for key, value in cleaned.items():
        items = value if key == 'days' and isinstance(value, list) else [value]
        if not all(_is_scalar(item) for item in items):
            return None, f"nested value in {key!r}"
    size = len(json.dumps(cleaned, separators=(',', ':')))
    if size > MAX_SCHEDULE_BYTES:
        return None, f"oversized ({size} bytes)"
    return cleaned, None


def _validate_worker_status(raw_status):
    """Validate status from worker payload. Returns a valid status string.

    A non-string is invalid like any unknown value; it is checked first
    because a list or dict is unhashable in a set test (#279).
    """
    if isinstance(raw_status, str) and raw_status in WORKER_ACCEPTED_STATUSES:
        return raw_status
    return WorkerStatus.IDLE


def _sanitize_cpu_name(cpu_name):
    """Sanitize cpu_name input, rejecting strings with HTML/script chars."""
    if not isinstance(cpu_name, str):
        return ''
    if not re.match(r'^[\w\s\-().@,/#+]*$', cpu_name, re.ASCII):
        return ''
    return cpu_name


def _validate_ui_url(raw_url):
    """Validate and return a ui_url, or None if invalid."""
    if not raw_url:
        return None
    try:
        URLValidator(schemes=['http', 'https'])(raw_url)
        return raw_url
    except DjangoValidationError:
        return None


def _validate_ui_cert_fingerprint(raw_value):
    """Validate and return a ui_cert_fingerprint, or '' if invalid.

    Accepts a 64-character lowercase hex string (SHA-256).
    Logs a warning and returns '' for non-conforming values.
    """
    if not raw_value:
        return ''
    if not isinstance(raw_value, str):
        logger.warning(
            "Rejecting non-string ui_cert_fingerprint: %r",
            type(raw_value).__name__,
        )
        return ''
    if not re.fullmatch(r'[0-9a-f]{64}', raw_value):
        logger.warning(
            "Rejecting invalid ui_cert_fingerprint: %r",
            raw_value[:80],
        )
        return ''
    return raw_value


def validate_settings_sig(raw_value):
    """Return the reported benchmark settings signature (64 lowercase hex), else ``''`` with a WARNING (BM-19).

    Never an error: a refused heartbeat would stop ``last_seen``.  A blank value makes no benchmark row
    current.
    """
    if isinstance(raw_value, str) and re.fullmatch(r'[0-9a-f]{64}', raw_value):
        return raw_value
    logger.warning(
        "Worker reported no valid benchmark_settings_sig (%r); storing ''.",
        raw_value[:80] if isinstance(raw_value, str) else type(raw_value).__name__,
    )
    return ''


def _validate_blender_platform(raw_value):
    """Return the reported Blender platform id if it is one of the six, else ``''`` with a WARNING (BS-MGR-1)."""
    if is_platform_id(raw_value):
        return raw_value
    logger.warning(
        "Worker reported no valid blender_platform (%r); storing ''.",
        raw_value[:40] if isinstance(raw_value, str) else type(raw_value).__name__,
    )
    return ''


def validate_software_version(raw_value):
    """Return the reported Sethlans version if it is a short plain version string, else ``''`` (FR-VC-3).

    Never an error: a refused heartbeat would stop ``last_seen``.
    """
    if isinstance(raw_value, str) and re.fullmatch(r'[0-9A-Za-z.+-]{1,32}', raw_value):
        return raw_value
    return ''


def _extract_gpu_name(available_tools):
    """Extract GPU name(s) from available_tools JSON."""
    if not isinstance(available_tools, dict):
        return ''
    details = available_tools.get('gpu_devices_details', [])
    if not isinstance(details, list):
        return ''
    names = [
        d.get('name', '') for d in details
        if isinstance(d, dict) and d.get('name')
    ]
    result = ', '.join(names)
    return result[:255]

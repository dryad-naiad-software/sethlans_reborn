# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker-poll filtering for ``GET /api/jobs/`` (Unreal foundation FR-RT-1..3, 15).

* :func:`apply_worker_poll_filters` runs **only** inside the worker-poll
  branch of ``JobViewSet.get_queryset`` (``status`` and
  ``assigned_worker__isnull`` both present), after the pause checks.  It
  selects each requested renderer's jobs through its strategy's
  ``poll_q``, leaves out the jobs the polling worker already failed (RT-4) and orders the
  result by priority, then oldest first (D7, PR-5, RT-11).
* :func:`apply_device_prefs_filter` applies to every list, as before.

``renderers`` absent means Blender only, so workers that predate the
renderer work never receive another renderer's jobs.
"""

import functools
import logging
import operator

from drf_spectacular.utils import OpenApiParameter, OpenApiTypes
from rest_framework.exceptions import ValidationError

from ..constants import RenderDevice, Renderer
from ..renderers import get_strategy
from ..renderers.blender_tail import parse_free_devices
from ..services.job_retry import failed_here_q

logger = logging.getLogger(__name__)

# Highest priority first (PR-5), then by ``queued_at``: when the job was made, or last re-queued after a failure
# (RT-11); ``id`` breaks ties between bulk-created children, whose per-instance defaults can coincide (FR-RT-15).
POLL_ORDERING = ('-priority', 'queued_at', 'id')

LIST_PARAMETERS = [
    OpenApiParameter(
        name='device_prefs',
        type=OpenApiTypes.STR,
        location=OpenApiParameter.QUERY,
        required=False,
        description=(
            "Comma-separated list of RenderDevice values (CPU, GPU, ANY) "
            "to include. Used by workers to filter for jobs matching "
            "their currently free slots. Empty or invalid values return "
            "HTTP 400. Example: ``device_prefs=GPU,ANY``."
        ),
    ),
    OpenApiParameter(
        name='available_versions',
        type=OpenApiTypes.STR,
        location=OpenApiParameter.QUERY,
        required=False,
        description=(
            "Comma-separated list of installed Blender versions "
            "(e.g. ``4.5.8,4.4.3``, at most 20) for worker-poll version "
            "filtering. Matches the exact version (X.Y.Z): a Blender job "
            "is returned only when its resolved version is listed. A "
            "worker poll without this parameter returns no Blender job."
        ),
    ),
    OpenApiParameter(
        name='renderers',
        type=OpenApiTypes.STR,
        location=OpenApiParameter.QUERY,
        required=False,
        description=(
            "Worker polls only: comma-separated Renderer values "
            "(BLENDER, UNREAL) the worker can render. Absent means "
            "BLENDER only. Invalid values return HTTP 400. A worker poll "
            "returns jobs by priority (highest first), then oldest first (queued_at, then id), "
            "and never a job that failed on the polling worker."
        ),
    ),
    OpenApiParameter(
        name='free_devices',
        type=OpenApiTypes.STR,
        location=OpenApiParameter.QUERY,
        required=False,
        description=(
            "Worker polls only: the worker's free render devices in the order its reservation "
            "would use them, comma-separated, at most 17: ``cpu``, a card key, or the card "
            "keys of a combined slot joined by ``+``. Anything else returns HTTP 400. When "
            "the device a job would use is more than 2x slower than the fastest "
            "available device of its class, a nearly finished Cycles animation or tiled job that "
            "started a job recently is left out of the answer. A poll without the parameter holds "
            "nothing. The claim does not re-check it."
        ),
    ),
    OpenApiParameter(
        name='unreal_builds',
        type=OpenApiTypes.STR,
        location=OpenApiParameter.QUERY,
        required=False,
        description=(
            "Worker polls only: comma-separated Unreal Engine builds "
            "(e.g. ``5.8.4-58902052``), at most 10. Ignored unless "
            "``renderers`` includes UNREAL."
        ),
    ),
]


def _parse_renderers(params):
    """Return the requested renderer set; absent means ``{BLENDER}``."""
    param = params.get('renderers')
    if param is None:
        return {Renderer.BLENDER.value}
    requested = {v.strip().upper() for v in param.split(',') if v.strip()}
    if not requested:
        raise ValidationError(
            f"renderers must be a non-empty CSV of {sorted(Renderer.values)}."
        )
    invalid = sorted(requested - set(Renderer.values))
    if invalid:
        raise ValidationError(
            f"Invalid renderers value(s): {invalid}. "
            f"Allowed: {sorted(Renderer.values)}."
        )
    return requested


def apply_worker_poll_filters(queryset, params, worker=None):
    """Restrict a worker poll to the requested renderers, highest priority then oldest first.

    Each renderer's strategy contributes one ``Q`` (Blender: the exact
    ``available_versions`` filter, BS-MGR-15), OR-ed together.  ``worker`` is
    the polling caller's ``Worker`` row, or ``None`` for a non-worker
    caller; it lets a strategy leave out jobs its claim check would
    refuse for that worker (FR-MS-5).

    Raises:
        rest_framework.exceptions.ValidationError: an invalid
            ``renderers`` value, or a strategy's own parameter error
            (HTTP 400).
    """
    renderers = _parse_renderers(params)
    parse_free_devices(params)  # a bad free_devices is 400 on any worker poll
    q = functools.reduce(
        operator.or_,
        (get_strategy(r).poll_q(params, worker) for r in sorted(renderers)),
    )
    queryset = queryset.filter(q)
    if worker is not None:
        queryset = queryset.filter(~failed_here_q(worker))  # RT-4: never the machine that failed it
    return queryset.order_by(*POLL_ORDERING)


def apply_device_prefs_filter(queryset, params):
    """Filter by device_prefs CSV query param (FR-9a, FR-9b).

    Parses a comma-separated list of RenderDevice values and
    restricts the queryset to jobs whose ``render_device`` is in the
    requested set. Invalid values or an empty parsed list raise a
    ValidationError (HTTP 400); the parameter being absent is a no-op.
    """
    param = params.get('device_prefs')
    if param is None:
        return queryset

    raw = [v.strip().upper() for v in param.split(',') if v.strip()]
    if not raw:
        raise ValidationError(
            "device_prefs must be a non-empty CSV of "
            f"{sorted(RenderDevice.values)}."
        )
    allowed = set(RenderDevice.values)
    invalid = [v for v in raw if v not in allowed]
    if invalid:
        raise ValidationError(
            f"Invalid device_prefs value(s): {invalid}. "
            f"Allowed: {sorted(allowed)}."
        )
    logger.debug(
        "Filtering jobs by device_prefs=%s.", raw,
    )
    return queryset.filter(render_device__in=raw)

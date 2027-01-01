# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``GET /api/farm-summary/``: three numbers about the farm for any person (UR-FS-1).

No machine names, no hardware, nobody else's work: ``machines_online`` (``online_q``), ``machines_busy``
(online with a RENDERING job, one ``EXISTS``), and ``jobs_ahead``: the queued jobs that sort before the
caller's first queued job in the poll order, where neither the job nor its project is paused.  ``jobs_ahead``
is ``null`` when the caller has no such job, and the count stops at ``JOBS_AHEAD_LIMIT + 1`` (more than 1,000).
``queue_paused`` says that the whole queue is paused (the page then says so, UR-FS-2).
"""

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes as perm_classes
from rest_framework.response import Response

from ..card_hold_rules import not_held_q
from ..constants import Renderer
from ..models import Job, JobStatus, QueueSetting, Worker
from ..permissions import IsPerson
from ..renderers.unreal_routing import owner_may_send_q
from ..worker_states import online_q
from .job_poll_filters import POLL_ORDERING

JOBS_AHEAD_LIMIT = 1000


def _waiting():
    """Queued jobs that a worker could be offered but for the queue: neither the job nor its project is paused.

    An Unreal job of an owner without the tick is held (UR-DO-4), and so is one of a version that stopped
    graphics cards (#785), so it is not ahead of anyone.
    """
    return Job.objects.filter(
        Q(renderer=Renderer.BLENDER) | owner_may_send_q() & not_held_q(),
        status=JobStatus.QUEUED, is_paused=False, asset__project__is_paused=False)


def jobs_ahead(user):
    """The number of waiting jobs before ``user``'s first waiting one; ``None`` if none.

    Counted up to ``JOBS_AHEAD_LIMIT + 1``, so a result above the limit means "more than 1,000".
    """
    first = _waiting().filter(asset__project__owner=user).order_by(*POLL_ORDERING).first()
    if first is None:
        return None
    before = _waiting().filter(
        Q(priority__gt=first.priority)
        | Q(priority=first.priority, queued_at__lt=first.queued_at)
        | Q(priority=first.priority, queued_at=first.queued_at, id__lt=first.id))
    return len(before.order_by().values_list('pk', flat=True)[:JOBS_AHEAD_LIMIT + 1])


@extend_schema(
    tags=['Management UI'],
    responses=inline_serializer('FarmSummary', {
        'machines_online': serializers.IntegerField(),
        'machines_busy': serializers.IntegerField(),
        'jobs_ahead': serializers.IntegerField(allow_null=True, help_text=(
            f"Queued jobs before the caller's first one; {JOBS_AHEAD_LIMIT + 1} means more than {JOBS_AHEAD_LIMIT}; "
            "null when the caller has none.")),
        'queue_paused': serializers.BooleanField(),
    }),
)
@api_view(['GET'])
@perm_classes([IsPerson])
def farm_summary(request):
    """How busy the farm is, in three numbers that name no machine and no one."""
    online = Worker.objects.filter(online_q(timezone.now()))
    rendering = Job.objects.filter(assigned_worker=OuterRef('pk'), status=JobStatus.RENDERING)
    return Response({
        'machines_online': online.count(),
        'machines_busy': online.filter(Exists(rendering)).count(),
        'jobs_ahead': jobs_ahead(request.user),
        'queue_paused': QueueSetting.get_instance().queue_paused,
    })

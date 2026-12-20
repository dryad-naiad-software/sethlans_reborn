# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``POST .../priority/`` (PR-6): change the priority of a job or of a parent.

One mixin for ``jobs/``, ``animations/``, ``tiled-jobs/`` and
``sequence-submissions/`` (admin only; the viewsets' own permission).  The body is
``{"priority": 0..3}`` as a real integer; anything else is 400.

* A parent (the viewset names its child FK column in
  ``priority_child_field``): in one transaction every child ``Job``, whatever
  its status, is set by one ``UPDATE`` filtered by that column, then the
  parent row (children first, then parent, as ``cancel_all_jobs`` orders
  them).  A sequence submission takes the project lock first
  (``priority_locks_project``), so a version being planned never creates
  pieces at the old value (Project, then Job rows: the NF-1 order).
* A job: 409 when it belongs to an animation, tiled job or version (the
  parent holds the priority), 409 for a pilot or a ``shots`` job (always
  Urgent); otherwise it is updated under its row lock.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from drf_spectacular.utils import OpenApiResponse, extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from ..constants import UnrealKind
from ..models import Animation, Job, Project, SequenceSubmission, TiledJob
from ..parent_status import lock_parent
from ..serializers.job_assignment_fields import PriorityField
from ..services.id_slices import id_slices
from ..services.row_locks import lock_own_rows
from ..services.unreal_pilot import lock_project

logger = logging.getLogger(__name__)

ALWAYS_FIRST = "Memory tests and shot discovery always run first."
_PARENTS = (
    ('animation_id', Animation, 'animation'),
    ('tiled_job_id', TiledJob, 'tiled job'),
    ('sequence_submission_id', SequenceSubmission, 'version'),
)


class PriorityBodySerializer(serializers.Serializer):
    """``POST .../priority/`` body."""

    priority = PriorityField(required=True)


_RESPONSES = {
    200: inline_serializer('PriorityChanged', {
        'priority': PriorityField(read_only=True),
        'updated_jobs': serializers.IntegerField(
            help_text="Jobs whose priority changed: the children of a parent, or 1 or 0 for one job."),
    }),
    400: OpenApiResponse(description='priority is missing or not 0, 1, 2 or 3.'),
    403: OpenApiResponse(description='Not an admin.'),
    404: OpenApiResponse(description='No such job, animation, tiled job or version.'),
    409: OpenApiResponse(description='A job of a parent, a memory test or a shot discovery: {"detail": "..."}.'),
}


def _parent_refusal(job):
    """The 409 text for a job that belongs to a parent, or ``None``."""
    for column, model, label in _PARENTS:
        parent_id = getattr(job, column)
        if parent_id is not None:
            name = model.objects.filter(pk=parent_id).values_list('name', flat=True).first()
            return f"This job belongs to {label} '{name}'; set the priority there."
    return None


class PriorityActionsMixin:
    """The ``priority/`` action of a viewset."""

    #: Name of the ``Job`` FK column pointing at this viewset's model; ``None`` on the job viewset.
    priority_child_field = None
    #: Lock the project first (sequence versions, whose pieces are made under that lock).
    priority_locks_project = False

    @extend_schema(request=PriorityBodySerializer, responses=_RESPONSES)
    @action(detail=True, methods=['post'], url_path='priority', parser_classes=[JSONParser])
    def set_priority(self, request, pk=None):
        """Set the priority (0 Low, 1 Normal, 2 High, 3 Urgent); a parent sets all its jobs."""
        body = PriorityBodySerializer(data=request.data)
        body.is_valid(raise_exception=True)
        value = body.validated_data['priority']
        if self.priority_child_field is None:
            try:
                pk = Job._meta.pk.to_python(pk)
            except DjangoValidationError:
                raise NotFound() from None
            return self._set_job_priority(pk, value)
        return self._set_parent_priority(pk, value)

    def _set_parent_priority(self, pk, value):
        model = self.get_queryset().model
        try:
            row = model.objects.filter(pk=pk).values('pk', 'project_id').first()
        except DjangoValidationError:
            row = None
        if row is None:
            raise NotFound()
        with transaction.atomic():
            if self.priority_locks_project:
                try:
                    lock_project(Project(pk=row['project_id']))
                except Project.DoesNotExist:
                    raise NotFound() from None
            children = Job.objects.filter(**{self.priority_child_field: pk})
            ids = list(lock_own_rows(children).order_by('pk').values_list('pk', flat=True))
            count = sum(Job.objects.filter(pk__in=chunk).exclude(priority=value).update(priority=value)
                        for chunk in id_slices(ids))
            if lock_parent(model, pk) is None:
                raise NotFound()
            model.objects.filter(pk=pk).update(priority=value)
        logger.info("Set priority %s on %s %s (%s jobs changed).", value, model.__name__, pk, count)
        return Response({'priority': value, 'updated_jobs': count})

    def _set_job_priority(self, pk, value):
        with transaction.atomic():
            job = lock_parent(Job, pk)
            if job is None:
                raise NotFound()
            if job.unreal_kind in (UnrealKind.PILOT, UnrealKind.SHOTS):
                return Response({'detail': ALWAYS_FIRST}, status=status.HTTP_409_CONFLICT)
            refusal = _parent_refusal(job)
            if refusal is not None:
                return Response({'detail': refusal}, status=status.HTTP_409_CONFLICT)
            changed = Job.objects.filter(pk=pk).exclude(priority=value).update(priority=value)
        logger.info("Set priority %s on job %s.", value, pk)
        return Response({'priority': value, 'updated_jobs': changed})

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Cascade pause / unpause / cancel / requeue / retry-assembly actions for parent viewsets.

Shared by ``TiledJobViewSet`` and ``AnimationViewSet``: each action
applies to every child ``Job`` of the parent.  The viewset names the
child FK in ``cascade_child_field`` and the parent refresh to run after
a requeue in ``cascade_dispatch`` (issue #219: ``QuerySet.update()``
bypasses ``post_save``, so the parent must be refreshed explicitly).
"""

import logging

from django.db import transaction
from drf_spectacular.utils import OpenApiResponse, extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from ..constants import TilingConfiguration
from ..models import Job, JobStatus
from ..ownership import still_visible
from ..permissions import IsAdmin
from ..services.assembly_recovery import RetryRefused
from ..services.cancel_render import CancelRefused, cancel_render
from ..services.cascade_requeue import RequeueRefused, lock_jobs_to_requeue
from ..services.job_retry import clear_failures
from ..services.id_slices import id_slices
from ..services.render_action_rules import PAUSABLE, RESUMABLE
from ..services.requeue_files import clear_files_of
from ..services.row_locks import lock_own_rows
from ..services.tile_check import StorageAway, find_unusable_tiles

logger = logging.getLogger(__name__)


class CascadeChildActionsMixin:
    """Mixin adding cascade pause/unpause/cancel/requeue actions."""

    #: Name of the ``Job`` FK pointing at this viewset's model.
    cascade_child_field = None

    def get_permissions(self):
        """Edits stay admin-only (UR-DO-1); the rest, the priority action too (UR-DO-3), follows ``permission_classes``."""
        if self.action in ('update', 'partial_update', 'retry_assembly'):
            return [IsAdmin()]
        return super().get_permissions()

    def cascade_dispatch(self, parent_pk):
        """Refresh the parent after a cascade requeue (override)."""
        raise NotImplementedError

    def retry_assembly_of(self, parent_pk):
        """Run the parent's failed assembly again; returns how many (override)."""
        raise NotImplementedError

    @extend_schema(
        tags=['Management UI'], request=None,
        responses={200: inline_serializer('RetryAssemblyResponse', {'retrying': serializers.IntegerField()}),
                   409: inline_serializer('RetryAssemblyRefused', {'error': serializers.CharField()})},
    )
    @action(detail=True, methods=['post'], url_path='retry-assembly')
    def retry_assembly(self, request, pk=None):
        """Admin only: assemble the tiles again after a failed assembly.

        Returns:
            200 ``{"retrying": n}``, the number of assemblies run again, once
            the runs have finished (read the object again for the result);
            409 when no assembly failed, a tile's image or row is missing, or
            the media folder cannot be reached.
        """
        parent = self.get_object()
        try:
            count = self.retry_assembly_of(parent.pk)
        except (RetryRefused, StorageAway) as exc:
            return Response({"error": str(exc)}, status=status.HTTP_409_CONFLICT)
        self._log_cascade('retried the assembly of', count, parent)
        return Response({"retrying": count})

    def _children(self, parent):
        return Job.objects.filter(**{self.cascade_child_field: parent})

    def _lock_ids(self, children):
        """Lock ``children`` ``FOR UPDATE`` in ascending pk order (issue #413); return the ids.

        The same order as the animation and project deletes, so two writers of one parent's
        Job rows queue behind each other instead of deadlocking on PostgreSQL/MySQL.
        Run inside ``transaction.atomic()``.
        """
        return list(lock_own_rows(children).order_by('pk').values_list('pk', flat=True))

    def _log_cascade(self, verb, count, parent):
        logger.info(
            f"Cascade {verb} {count} child jobs for "
            f"{type(parent).__name__} '{parent.name}' (ID: {parent.pk})."
        )

    @action(detail=True, methods=['post'])
    def pause(self, request, pk=None):
        """Cascade pause: pause all QUEUED child jobs."""
        parent = self.get_object()
        with transaction.atomic():
            ids = self._lock_ids(self._children(parent).filter(PAUSABLE))
            count = sum(Job.objects.filter(pk__in=chunk).update(is_paused=True) for chunk in id_slices(ids))
        self._log_cascade('paused', count, parent)
        return Response({"paused": count})

    @action(detail=True, methods=['post'])
    def unpause(self, request, pk=None):
        """Cascade unpause: unpause all paused QUEUED child jobs."""
        parent = self.get_object()
        with transaction.atomic():
            ids = self._lock_ids(self._children(parent).filter(RESUMABLE))
            count = sum(Job.objects.filter(pk__in=chunk).update(is_paused=False) for chunk in id_slices(ids))
        self._log_cascade('unpaused', count, parent)
        return Response({"unpaused": count})

    @extend_schema(
        tags=['Management UI'], request=None,
        responses={200: inline_serializer('CascadeCancelResponse', {
                       'canceled': serializers.IntegerField(help_text="How many waiting and running pieces were canceled.")}),
                   404: OpenApiResponse(description='No such render.'),
                   409: inline_serializer('CascadeCancelRefused', {
                       'error': serializers.CharField(help_text="Why, as a plain sentence.")})},
    )
    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """Cancel the render: its waiting, paused and running pieces end, the finished ones stay.

        The render becomes CANCELED with an end time and no video is made. The finished frames of an
        animation can still be downloaded; frames whose tiles are being joined are joined to the end.
        requeue/ takes the render up again and renders only what was canceled or had failed.

        Returns:
            200 ``{"canceled": n}``; 409 when it is already finished or canceled, or when only the
            joining of its pictures is left.
        """
        parent = self.get_object()
        try:
            count = cancel_render(parent, self.cascade_child_field,
                                  lambda: still_visible(type(parent), parent.pk, request))
        except type(parent).DoesNotExist:
            raise NotFound() from None
        except CancelRefused as exc:
            return Response({"error": str(exc)}, status=status.HTTP_409_CONFLICT)
        self._log_cascade('canceled', count, parent)
        return Response({"canceled": count})

    @extend_schema(
        request=None,
        responses={200: inline_serializer('CascadeRequeueResponse', {'requeued': serializers.IntegerField()}),
                   409: inline_serializer('CascadeRequeueRefused', {'error': serializers.CharField()})},
    )
    @action(detail=True, methods=['post'])
    def requeue(self, request, pk=None):
        """Cascade requeue: requeue all ERROR/CANCELED child jobs.

        After a failed image assembly, the DONE tiles whose image is missing,
        unreadable or the wrong size are requeued too; good tiles are kept.

        Unless it is refused, always refreshes the parent afterwards, even
        when nothing was requeued, so a parent left out of date (e.g.
        RENDERING with every child DONE) catches up: it can be assembled or
        completed here.

        Returns:
            200 ``{"requeued": n}``; 409 when a tile of an unfinished tiled
            job was deleted, or when tiles of an animation were deleted and
            its other frames have nothing to requeue (create it again), or
            when the media folder cannot be reached.
        """
        parent = self.get_object()
        unusable = {}
        try:
            if self.cascade_child_field == 'tiled_job' or parent.tiling_config != TilingConfiguration.NONE:
                unusable = find_unusable_tiles(parent)  # reads files: before anything is locked
            count = self._requeue_children(parent, unusable)
        except (RequeueRefused, StorageAway) as exc:
            return Response({"error": str(exc)}, status=status.HTTP_409_CONFLICT)
        self._log_cascade('requeued', count, parent)
        return Response({"requeued": count})

    def _requeue_children(self, parent, unusable):
        with transaction.atomic():
            # RT-7: lock the children first (ascending id), then re-queue and clear the failure rows
            # of that same id list.
            ids = lock_jobs_to_requeue(parent, self._children(parent), unusable)
            # #252: read the file names before the update erases them; the files go on commit.
            count = 0
            for chunk in id_slices(ids):  # SQLite's parameter limit (#413)
                count += Job.objects.filter(pk__in=chunk).update(
                    **clear_files_of(chunk),
                    status=JobStatus.QUEUED,
                    assigned_worker=None,
                    started_at=None,
                    completed_at=None,
                    error_message='',
                    last_output='',
                    auto_requeue_count=0,
                    is_paused=False,
                    unreal_memory_report=None,
                )
                clear_failures(chunk)
            self.cascade_dispatch(parent.pk)
        return count

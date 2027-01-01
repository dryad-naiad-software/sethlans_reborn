# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

import logging
from functools import partial

from django.db import transaction
from ..ownership import OwnedFilterBackend, OwnedQuerysetMixin
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import viewsets
from rest_framework.parsers import FileUploadParser, MultiPartParser

from ..client_token_scope import ClientTokenScopeMixin
from ..constants import AssetSourceType
from ..models import Asset, Job, RecordResult
from ..renderers import UnsupportedRendererError, strategy_for_source_type
from ..services import media_remove
from ..services.delete_locks import lock_for_delete
from ..services.render_records import lock_and_record_deleted, record_exits
from ..permissions import IsAdmin, IsPersonOrWorkerReadOnly
from ..serializers import AssetSerializer
from ..unreal_gate import require_unreal
from .asset_card_hold import AssetCardHoldMixin
from .asset_scene_actions import AssetSceneActionsMixin

logger = logging.getLogger(__name__)


def remove_deleted_scene(name):
    """Remove a deleted asset's scene file (review D-M5); never raises, the start sweep is the fallback."""
    try:
        gone = media_remove.remove_scene_file(name)
    except (OSError, ValueError) as exc:
        logger.warning("Not removing a deleted asset's scene file: %s", exc.__class__.__name__)
        return
    if not gone:
        logger.warning("A deleted asset's scene file stays until the next start sweep.")


@extend_schema_view(
    list=extend_schema(tags=['Management UI']),
    retrieve=extend_schema(tags=['Management UI']),
    create=extend_schema(tags=['Management UI'], responses={
        201: AssetSerializer,
        400: OpenApiResponse(description='A bad body, or {"code": "scene_limit", "detail": ...} when the scenes '
                                         'of the caller would pass the limit (UR-DO-6; admins are exempt).'),
        403: OpenApiResponse(description='{"code": "account_inactive"}: the caller is no longer an active person '
                                         'when the scene is stored (UR-DO-6).'),
    }),
    update=extend_schema(tags=['Management UI']),
    partial_update=extend_schema(tags=['Management UI']),
    destroy=extend_schema(tags=['Management UI']),
)
class AssetViewSet(ClientTokenScopeMixin, OwnedQuerysetMixin, AssetSceneActionsMixin, AssetCardHoldMixin,
                   viewsets.ModelViewSet):
    """
    API endpoint for uploading and managing scene assets (a .blend or a .zip
    holding one, Blender scenes SC-UP) and shared-project assets.
    Scenes are uploaded as multipart/form-data, streamed to disk and hashed
    on the way (#269); see ``AssetSceneActionsMixin`` for the scene actions.
    """
    permission_classes = [IsPersonOrWorkerReadOnly]
    # #430: the nested project and its Blender version in the same query (no N+1 on the list).
    queryset = Asset.objects.select_related('project__blender_version')
    serializer_class = AssetSerializer
    parser_classes = (MultiPartParser, FileUploadParser)
    filter_backends = [OwnedFilterBackend]
    filterset_fields = ['project']

    def get_permissions(self):
        """PUT and PATCH stay admin-only; everything else follows ``permission_classes`` (UR-DO-1)."""
        if self.action in ('update', 'partial_update'):
            return [IsAdmin()]
        return super().get_permissions()

    def perform_destroy(self, instance):
        """Take the delete's locks first, in lock order, then delete (FR-PM-10, issue #288).

        The cascade deletes the asset's measurement records, jobs and
        sequence rows.  For a renderer with measurement records: the
        project's row, the asset's Job rows, the Worker rows of its records,
        its records, discoveries and submissions, each by pk
        (``delete_locks.lock_for_delete``), before Django's delete collector
        runs.  An asset whose project was deleted meanwhile deletes nothing.
        Assets without measurements lock only their Job rows.  A job that renders
        gets its line in the render history first (#885).

        A scene file (up to 10 GiB) is removed once the delete commits, not
        only by the next start sweep (review D-M5); a failure, such as a file
        in use on Windows, is logged and left to the sweep.
        """
        try:
            strategy = strategy_for_source_type(instance.source_type)
        except UnsupportedRendererError:
            strategy = None
        scene_name = instance.blend_file.name if instance.blend_file else ''
        with transaction.atomic():
            jobs = Job.objects.filter(asset=instance)
            if strategy is None or not strategy.supports('pilot_measurement'):
                lock_and_record_deleted(jobs)
                instance.delete()
            # ``project_id``, never the lazy ``instance.project``: a project
            # deleted meanwhile is found under the lock (``lock_for_delete``).
            elif lock_for_delete(strategy, instance.project_id, jobs, asset=instance):
                record_exits(jobs, RecordResult.CANCELED)
                instance.delete()
            else:
                return None
            if scene_name:
                transaction.on_commit(partial(remove_deleted_scene, scene_name), robust=True)
        return None

    def create(self, request, *args, **kwargs):
        if request.data.get('source_type') == AssetSourceType.SHARED_PROJECT:
            require_unreal(request)  # UR-DO-4: an Unreal project's asset needs the tick
        logger.info(
            "Asset upload request: data_keys=%s, files_keys=%s, "
            "content_type=%s",
            list(request.data.keys()),
            list(request.FILES.keys()),
            request.content_type,
        )
        for key, value in request.data.items():
            if hasattr(value, 'name'):
                logger.info("  %s: file=%s size=%s", key, value.name, value.size)
            else:
                logger.info("  %s: %r", key, value)
        response = super().create(request, *args, **kwargs)
        if response.status_code >= 400:
            logger.warning("Asset upload failed: %s %s", response.status_code, response.data)
        return response

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

import logging

from ..ownership import OwnedFilterBackend, OwnedQuerysetMixin
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.parsers import FileUploadParser, MultiPartParser
from rest_framework.response import Response

from ..client_token_scope import ClientTokenScopeMixin
from ..constants import AssetSourceType
from ..models import Asset
from ..services.asset_delete import delete_asset
from ..permissions import IsAdmin, IsPersonOrWorkerReadOnly
from ..serializers import AssetSerializer
from ..unreal_gate import require_unreal
from .asset_card_hold import AssetCardHoldMixin
from .asset_scene_actions import AssetSceneActionsMixin
from .asset_upload_check import AssetUploadCheckMixin

logger = logging.getLogger(__name__)


@extend_schema_view(
    list=extend_schema(tags=['Management UI']),
    retrieve=extend_schema(tags=['Management UI']),
    create=extend_schema(tags=['Management UI'], responses={
        201: AssetSerializer,
        400: OpenApiResponse(description='A bad body, or {"code": "scene_limit", "detail": ...} when the scenes '
                                         'of the caller would pass the limit (UR-DO-6; admins are exempt).'),
        403: OpenApiResponse(description='{"code": "account_inactive"}: the caller is no longer an active person '
                                         'when the scene is stored (UR-DO-6).'),
        507: OpenApiResponse(description='{"code": "disk_full", "detail": ...}: the disk of the manager has no room '
                                         'for the scene.'),
    }),
    update=extend_schema(tags=['Management UI']),
    partial_update=extend_schema(tags=['Management UI']),
    destroy=extend_schema(tags=['Management UI'], responses={
        204: None,
        409: OpenApiResponse(
            description='{"error": "An image, video or sound file made from this scene is still being built; ..."}'),
    }),
)
class AssetViewSet(ClientTokenScopeMixin, OwnedQuerysetMixin, AssetSceneActionsMixin, AssetCardHoldMixin,
                   AssetUploadCheckMixin, viewsets.ModelViewSet):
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

    def destroy(self, request, *args, **kwargs):
        """Delete the scene with its rows locked in the shared order first (#288, #899); 409 while a build runs."""
        refused = delete_asset(self.get_object())
        if refused is not None:
            return Response({'error': refused.message}, status=refused.status)
        return Response(status=status.HTTP_204_NO_CONTENT)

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

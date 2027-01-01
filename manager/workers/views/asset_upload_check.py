# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``GET /api/assets/upload-check/?size=<bytes>``: may a scene of this size come?

The upload itself may be refused from its headers while the browser still
sends, and a browser that is still sending does not always read the answer.
So a page, and the Blender add-on, asks here first and can show the reason
before anything is sent.
The same checks run again at the upload, which alone decides: nothing is
reserved here.
"""
import logging

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response

from sethlans_manager import disk_reserve
from sethlans_manager.parsers import FiniteJSONParser

from ..permissions import IsPerson
from ..services import scene_limit
from ..services.scene_info import upload as scene_upload
from ..upload_room import DiskFull


class _SizeSerializer(serializers.Serializer):
    size = serializers.IntegerField(min_value=0)


class AssetUploadCheckMixin:
    """``upload-check/`` for ``AssetViewSet``."""

    @extend_schema(
        tags=['Management UI'], request=None, filters=False,
        parameters=[OpenApiParameter('size', OpenApiTypes.INT64, required=True, description='The file, in bytes.')],
        responses={
            204: OpenApiResponse(description='A scene of this size may be sent now.'),
            400: OpenApiResponse(description='A bad size, {"blend_file": [...]} for a file that is too large, or '
                                             '{"code": "scene_limit", "detail": ...}.'),
            507: OpenApiResponse(description='{"code": "disk_full", "detail": ...}'),
        })
    @action(detail=False, methods=['get'], url_path='upload-check', parser_classes=[FiniteJSONParser],
            permission_classes=[IsPerson], pagination_class=None)
    def upload_check(self, request):
        """Whether a scene file of ``size`` bytes would be taken now; the upload checks it again."""
        asked = _SizeSerializer(data=request.query_params)
        asked.is_valid(raise_exception=True)
        size = asked.validated_data['size']
        try:
            scene_upload.check_size(size)
        except serializers.ValidationError as too_large:
            raise serializers.ValidationError({'blend_file': too_large.detail}) from None
        scene_limit.check_size(request.user, size)
        if disk_reserve.body_refusal(request.path, size, logging.DEBUG) is not None:
            raise DiskFull()
        return Response(status=status.HTTP_204_NO_CONTENT)

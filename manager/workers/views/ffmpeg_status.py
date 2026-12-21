# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``GET /api/ffmpeg-status/`` — role-aware FFmpeg / video-assembly status.

Authentication: ``WorkerTokenAuthentication`` (workers) and
``SessionAuthentication`` (Angular admin via cookie).
Permission: ``IsAuthenticated``.

Regular users get ``{ "video_assembly_ready": <bool> }``.
Staff users additionally get an ``ffmpeg`` block with
``source / version / path / status / error``.

The response carries ``Cache-Control: no-store`` because status changes
at most once per process lifetime (boot transition); no intermediary
should cache the path or error.

This endpoint is a one-shot read.  No polling cadence — pages fetch
once on load.
"""

from drf_spectacular.utils import (
    OpenApiResponse, PolymorphicProxySerializer, extend_schema,
)
from ..worker_token_auth import WorkerTokenAuthentication
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import roles
from ..permissions import NotPendingWorker
from ..session_auth import BrowserSessionAuthentication
from ..serializers.ffmpeg_status import (
    FFmpegStatusAdminSerializer, FFmpegStatusSerializer,
)
from ..services import parts_check


class FFmpegStatusView(APIView):
    """Role-aware FFmpeg status endpoint."""

    authentication_classes = [WorkerTokenAuthentication, BrowserSessionAuthentication]
    permission_classes = [IsAuthenticated, NotPendingWorker]

    @extend_schema(
        tags=["Management UI"],
        responses={
            # The proxy's name must differ from the leaf components:
            # drf-spectacular names FFmpegStatusSerializer
            # "FFmpegStatus", and a proxy with the same name becomes a
            # oneOf that refers to itself (issue #282).
            200: PolymorphicProxySerializer(
                component_name="FFmpegStatusResponse",
                serializers=[
                    FFmpegStatusSerializer,
                    FFmpegStatusAdminSerializer,
                ],
                resource_type_field_name=None,
            ),
            401: OpenApiResponse(
                description="Authentication required.",
            ),
        },
        description=(
            "Role-aware FFmpeg / video-assembly status. Regular users "
            "get a single boolean (`video_assembly_ready`); staff "
            "users additionally get an `ffmpeg` block with source, "
            "version, path, status, and error. Status changes at most "
            "once per process lifetime; the response carries "
            "`Cache-Control: no-store`."
        ),
    )
    def get(self, request):
        snapshot = parts_check.get_status("ffmpeg")
        if roles.is_admin(request.user):
            serializer = FFmpegStatusAdminSerializer(snapshot)
        else:
            serializer = FFmpegStatusSerializer(snapshot)
        response = Response(serializer.data)
        response["Cache-Control"] = "no-store"
        return response

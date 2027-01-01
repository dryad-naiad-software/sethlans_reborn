# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene actions of ``AssetViewSet`` (Blender scenes SC-UP-2, SC-UP-5,
SC-UP-8).

* ``initialize_request`` installs the hashing upload handler on the Django
  request before DRF wraps it, so the CSRF check of
  ``SessionAuthentication`` (it reads ``request.POST``) already streams the
  upload to disk and hashes it (#269).
* ``perform_authentication`` makes the first scene-limit check (UR-DO-6) on ``Content-Length``,
  before the body is parsed.
* ``POST <id>/choose-blend/`` (admin, JSON ``{"blend_path": ...}``) and
  ``POST <id>/read-scene/`` (admin, no body) read the scene and write with
  one conditional update (``services.scene_info.actions``).
* ``GET <id>/scene/`` (token-authenticated worker) serves the scene file
  only while the caller holds a RENDERING job on the asset; anything else
  is a 404 with no body. A session is never authenticated here (401), and
  a token that is not a worker's gets 403.
"""
from django.http import FileResponse, Http404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiResponse, extend_schema, inline_serializer
from rest_framework import serializers, status
from ..worker_token_auth import WorkerTokenAuthentication
from rest_framework.decorators import action
from rest_framework.response import Response

from sethlans_manager.parsers import FiniteJSONParser

from .. import upload_room
from ..client_token_auth import bearer_keyword
from ..constants import AssetSourceType
from ..models import Job, JobStatus
from ..permissions import IsAcceptedWorker, IsPerson
from ..serializers import AssetSerializer
from ..services import scene_limit
from ..services.scene_info import actions as scene_actions
from ..upload_hashing import HashingTemporaryFileUploadHandler

# choose-blend takes one short JSON object; its path is an upload path in
# ``body_limits`` (``/api/assets/*``), so the view caps what it parses.
CHOOSE_BODY_LIMIT = 16 * 1024
BODY_TOO_LARGE = "Request body too large."

_CHOOSE_REQUEST = inline_serializer('ChooseBlendRequest', {
    'blend_path': serializers.CharField(help_text="One of the asset's blend_candidates."),
})


def _choose_problem(request):
    """The 400 body for a choose-blend request that is not exactly ``{"blend_path": "<text>"}``, else ``None``."""
    data = request.data
    if not isinstance(data, dict) or set(data) != {'blend_path'}:
        keys = sorted(set(data) - {'blend_path'}) if isinstance(data, dict) else []
        text = f"Unknown fields: {', '.join(keys[:5])}." if keys else "Send exactly {\"blend_path\": \"...\"}."
        return {'non_field_errors': [text]}
    if not isinstance(data['blend_path'], str):
        return {'blend_path': ["Must be a string."]}
    return None


class AssetSceneActionsMixin:
    """``initialize_request`` and the scene actions of ``AssetViewSet``."""

    def initialize_request(self, request, *args, **kwargs):
        if not hasattr(request, '_files'):
            request.upload_handlers = [upload_room.for_scenes(request), HashingTemporaryFileUploadHandler(request)]
        return super().initialize_request(request, *args, **kwargs)

    def perform_authentication(self, request):
        """The first scene-limit check (UR-DO-6), on ``Content-Length`` before the body is parsed.

        A session is read from the Django request first: DRF's CSRF check parses the body. A client
        token is authenticated first (that reads no body), so the check follows right after it.
        """
        if self.action != 'create' or request.method != 'POST':
            return super().perform_authentication(request)
        length = request.META.get('CONTENT_LENGTH')
        if bearer_keyword(request):
            super().perform_authentication(request)
            return scene_limit.check_early(request.user, length)
        scene_limit.check_early(getattr(request._request, 'user', None), length)
        return super().perform_authentication(request)

    def _answer(self, asset, answer):
        if answer.status != status.HTTP_200_OK:
            return Response(answer.body, status=answer.status)
        asset.refresh_from_db()
        return Response(self.get_serializer(asset).data)

    @extend_schema(tags=['Management UI'], request=_CHOOSE_REQUEST, responses={
        200: OpenApiResponse(AssetSerializer, description='The asset, read with the chosen .blend.'),
        400: OpenApiResponse(description='Not a zip scene, not a candidate, or a bad body.'),
        409: OpenApiResponse(description='{"blend_path": ["The .blend was already chosen."]}'),
        413: OpenApiResponse(description='The body is larger than 16 KiB.'),
    })
    @action(detail=True, methods=['post'], url_path='choose-blend', parser_classes=[FiniteJSONParser],
            permission_classes=[IsPerson])
    def choose_blend(self, request, pk=None):
        """Choose the ``.blend`` of a zip scene and read it (SC-UP-5)."""
        try:
            length = int(request.META.get('CONTENT_LENGTH') or 0)
        except ValueError:
            length = 0
        if length > CHOOSE_BODY_LIMIT:
            return Response({'detail': BODY_TOO_LARGE}, status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
        asset = self.get_object()
        problem = _choose_problem(request)
        if problem is not None:
            return Response(problem, status=status.HTTP_400_BAD_REQUEST)
        return self._answer(asset, scene_actions.choose_blend(asset, request.data['blend_path']))

    @extend_schema(tags=['Management UI'], request=None, responses={
        200: OpenApiResponse(AssetSerializer, description='The asset with its new read.'),
        409: OpenApiResponse(description='{"scene_status": ["Only a scene whose read failed can be read again."]}'),
    })
    @action(detail=True, methods=['post'], url_path='read-scene', permission_classes=[IsPerson])
    def read_scene(self, request, pk=None):
        """Read a ``failed`` scene again, for example after "busy" (SC-UP-5)."""
        asset = self.get_object()
        return self._answer(asset, scene_actions.read_again(asset))

    @extend_schema(tags=['Worker Agent'], responses={
        (200, 'application/octet-stream'): OpenApiTypes.BINARY,
        404: OpenApiResponse(description='No RENDERING job of this worker on the asset, or no scene file.'),
    })
    @action(detail=True, methods=['get'], url_path='scene', authentication_classes=[WorkerTokenAuthentication],
            permission_classes=[IsAcceptedWorker])
    def scene(self, request, pk=None):
        """The scene file, for a worker holding a RENDERING job on the asset (SC-UP-8)."""
        try:
            asset = self.get_object()
        except Http404:
            return Response(status=status.HTTP_404_NOT_FOUND)
        held = Job.objects.filter(
            asset=asset, assigned_worker=request.user.worker_profile, status=JobStatus.RENDERING,
        ).exists()
        path = scene_actions.stored_path(asset) if asset.source_type == AssetSourceType.BLEND_FILE else None
        if not held or path is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        name = f"scene.{asset.scene_kind or 'blend'}"
        return FileResponse(open(path, 'rb'), as_attachment=True, filename=name,
                            content_type='application/octet-stream')

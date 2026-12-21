# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``/api/animation-videos/``: each animation video as its own record
(video-output spec VO-VID-5, VO-VID-6; G2).

* ``GET /api/animation-videos/?animation=<id>`` and ``GET .../<id>/``;
* ``POST /api/animation-videos/`` with ``{"animation": <id>,
  "video_settings": {...}}`` makes another video of a DONE animation;
* ``POST .../<id>/retry/`` builds an ``ERROR`` video again;
* ``GET .../<id>/download/`` serves a ``DONE`` video's file;
* ``DELETE .../<id>/`` deletes a video that is not being built.

There is no PUT or PATCH.  The writes and their locks are in
``services.animation_video_writes``.  Every refusal of the actions,
an unknown video id included, is ``{"error": "..."}``.  The download (#398) checks the stored
name with ``checked_path`` (a ``commonpath`` check, not a string prefix)
and answers 404, never 500, for a file that is missing, not a regular file
or gone by the time it is opened.
"""

import logging
import os
import stat

from django.http import FileResponse, Http404
from django.utils.text import slugify
from ..ownership import OwnedFilterBackend, OwnedQuerysetMixin, visible_to
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from ..constants_video import CONTAINER_CONTENT_TYPES, VideoStatus
from ..models import Animation, AnimationVideo
from ..models.upload_paths_sequence import checked_path
from ..permissions import IsPerson
from ..serializers.animation_videos import AnimationVideoCreateSerializer, AnimationVideoSerializer
from ..services import animation_video_writes as writes

logger = logging.getLogger(__name__)

NO_VIDEO = "No video available for download."

_REFUSAL = OpenApiResponse(description='{"error": "..."}')
_TAGS = ['Management UI']
_VIDEO_FILE = OpenApiResponse(OpenApiTypes.BINARY, description="The video file, typed by its container.")


def _refused(exc):
    return Response({'error': exc.message}, status=exc.status)


def _not_available():
    return Response({'error': NO_VIDEO}, status=status.HTTP_404_NOT_FOUND)


def _open_video(video):
    """The opened file of a ``DONE`` video, or ``None`` (#398: never a 500)."""
    if video.status != VideoStatus.DONE or not video.file:
        return None
    try:
        path = checked_path(video.file.storage, video.file.name)
    except ValueError:
        logger.warning("Video download refused: %s resolves outside MEDIA_ROOT.", video.file.name)
        return None
    if not os.path.isfile(path):
        return None
    try:
        handle = open(path, 'rb')
    except OSError:
        return None
    if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
        handle.close()
        return None
    return handle


@extend_schema_view(
    list=extend_schema(tags=_TAGS),
    retrieve=extend_schema(tags=_TAGS),
    destroy=extend_schema(tags=_TAGS, responses={204: None, 404: _REFUSAL, 409: _REFUSAL}),
)
class AnimationVideoViewSet(
    OwnedQuerysetMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet,
):
    """The videos of animations: list, make another, retry, download, delete."""

    permission_classes = [IsPerson]
    queryset = AnimationVideo.objects.select_related('animation__project')
    serializer_class = AnimationVideoSerializer
    filter_backends = [OwnedFilterBackend]
    filterset_fields = ['animation']

    def animation_queryset(self):
        """The animations a video may be made from: the caller's own (UR-OW-2)."""
        return visible_to(Animation.objects.select_related('project'), self.request)

    def _video(self):
        """The video of the URL, or ``None`` (the actions answer 404 ``{"error": ...}``)."""
        try:
            return self.get_object()
        except Http404:
            return None

    def _row(self, video, code=status.HTTP_200_OK):
        return Response(AnimationVideoSerializer(video, context=self.get_serializer_context()).data, status=code)

    @extend_schema(
        tags=_TAGS, request=AnimationVideoCreateSerializer,
        responses={201: AnimationVideoSerializer, 400: OpenApiResponse(description='Invalid video settings.'),
                   404: _REFUSAL, 409: _REFUSAL},
    )
    def create(self, request):
        """Make another video of a DONE animation with new settings (VO-VID-5)."""
        body = AnimationVideoCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            video = writes.create_video(
                body.validated_data['animation'], body.validated_data['video_settings'], self.animation_queryset())
        except writes.Refused as exc:
            return _refused(exc)
        return self._row(video, status.HTTP_201_CREATED)

    def destroy(self, request, pk=None):
        """Delete a video that is not being built; its file goes after the commit (VO-VID-6)."""
        video = self._video()
        if video is None:
            return _refused(writes.Refused(status.HTTP_404_NOT_FOUND, writes.VIDEO_GONE))
        try:
            writes.delete_video(video)
        except writes.Refused as exc:
            return _refused(exc)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(tags=_TAGS, request=None, responses={200: AnimationVideoSerializer, 400: _REFUSAL,
                                                        404: _REFUSAL, 409: _REFUSAL})
    @action(detail=True, methods=['post'])
    def retry(self, request, pk=None):
        """Build a failed video again with its own settings (VO-VID-6)."""
        video = self._video()
        if video is None:
            return _refused(writes.Refused(status.HTTP_404_NOT_FOUND, writes.VIDEO_GONE))
        try:
            video = writes.retry_video(video)
        except writes.Refused as exc:
            return _refused(exc)
        return self._row(video)

    @extend_schema(tags=_TAGS, responses={
        **{(200, content_type): _VIDEO_FILE for content_type in sorted(set(CONTAINER_CONTENT_TYPES.values()))},
        404: OpenApiResponse(description=f'{{"error": "{NO_VIDEO}"}}'),
    })
    @action(detail=True, methods=['get'])
    def download(self, request, pk=None):
        """The ``DONE`` video's file as an attachment (VO-VID-6, #398)."""
        video = self._video()
        handle = None if video is None else _open_video(video)
        if handle is None:
            return _not_available()
        container = video.settings.get('container', '')
        name = f"{slugify(video.animation.name) or 'animation'}_v{video.pk}.{container}"
        return FileResponse(handle, as_attachment=True, filename=name,
                            content_type=CONTAINER_CONTENT_TYPES.get(container, 'application/octet-stream'))

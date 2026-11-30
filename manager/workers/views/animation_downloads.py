# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The frames zip of an animation (video-output spec VO-ZIP-1..4, G1).

``GET /api/animations/<id>/download/`` streams the animation's DONE frames
as a stored ZIP64 zip through ``zip_stream`` (:data:`SLOTS`,
:class:`SlotStream`), as the sequence frame downloads do: no frame cap, no
temporary file, about one 1 MiB chunk in memory.

Order of checks (VO-ZIP-3):

1. the animation comes from the viewset's ``get_object()`` (its queryset
   and permissions, so later per-user scoping covers it too);
2. a zip slot is taken; every slot busy is 429;
3. every frame is checked and, on any failure, the slot is given back:
   no DONE frame is 404; a DONE frame with no stored file, a file outside
   ``MEDIA_ROOT``, one that is not a readable regular file, or one whose
   extension is not a Blender frame format is 409 naming its entry;
4. the lease is renewed (``zip_response``; 429 when it expired during the
   checks) and the zip streams.  A frame is never skipped.

Entries come from one ordered query (VO-ZIP-2): the frame jobs of an
untiled animation, the assembled frames of a tiled one.  Entry names are
``frame_<n:04d><ext>`` and the download is ``<animation slug>.zip``, both
manager-made.
"""

import logging
import os

from django.utils.text import slugify
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response

from ..constants import FORMAT_EXTENSIONS, TilingConfiguration
from ..models import AnimationFrame, AnimationFrameStatus, Job, JobStatus
from ..models.upload_paths_sequence import checked_path
from .zip_stream import SLOTS, ZIP_BUSY, readable_file, zip_response

logger = logging.getLogger(__name__)

NO_FRAMES = "No completed frames available for download."
FRAME_MISSING = "A frame file of this animation is missing or unreadable ({entry}); render that frame again."
FRAME_EXTENSIONS = frozenset(FORMAT_EXTENSIONS.values())

_SCHEMA = extend_schema(tags=['Management UI'], responses={
    (200, 'application/zip'): OpenApiResponse(
        OpenApiTypes.BINARY, description="The animation's DONE frames as a streamed zip."),
    404: OpenApiResponse(description=f'{{"error": "{NO_FRAMES}"}}'),
    409: OpenApiResponse(description='{"error": "A frame file of this animation is missing or unreadable ..."}'),
    429: OpenApiResponse(description=f'{{"error": "{ZIP_BUSY}"}}'),
})


def frame_rows(animation):
    """``(model, rows)``: the animation's DONE frames as ordered ``(frame number, stored name)`` rows (VO-ZIP-2)."""
    if animation.tiling_config == TilingConfiguration.NONE:
        rows = Job.objects.filter(animation=animation, status=JobStatus.DONE).order_by(
            'start_frame').values_list('start_frame', 'output_file')
        return Job, rows
    rows = AnimationFrame.objects.filter(animation=animation, status=AnimationFrameStatus.DONE).order_by(
        'frame_number').values_list('frame_number', 'output_file')
    return AnimationFrame, rows


def checked_entries(rows, storage):
    """``(entries, problem)``: ``(arcname, absolute path)`` per row, or the first entry that fails (VO-ZIP-3).

    A row fails when it has no stored file, its extension is not a Blender
    frame format, it resolves outside ``MEDIA_ROOT``, or it is not a
    readable regular file; ``entries`` is then ``None``.
    """
    entries = []
    for frame, name in rows:
        extension = os.path.splitext(name or '')[1].lower()
        entry = f'frame_{int(frame):04d}{extension}'
        if not name or extension not in FRAME_EXTENSIONS:
            return None, entry
        try:
            path = checked_path(storage, name)
        except ValueError:
            logger.warning("Frames zip refused: %s resolves outside MEDIA_ROOT.", name)
            return None, entry
        if not readable_file(path):
            return None, entry
        entries.append((entry, path))
    return entries, None


def _busy():
    return Response({'error': ZIP_BUSY}, status=status.HTTP_429_TOO_MANY_REQUESTS)


class AnimationDownloadsMixin:
    """The frames zip action of ``AnimationViewSet``."""

    @_SCHEMA
    @action(detail=True, methods=['get'], url_path='download')
    def download(self, request, pk=None):
        """The animation's DONE frames as a streamed zip, every frame checked first (VO-ZIP-1..3)."""
        animation = self.get_object()
        name = f"{slugify(animation.name) or 'animation'}.zip"
        lease = SLOTS.take()
        if lease is None:
            return _busy()
        try:
            model, rows = frame_rows(animation)
            entries, problem = checked_entries(rows, model._meta.get_field('output_file').storage)
        except BaseException:
            lease.give_back()
            raise
        if problem is not None or not entries:
            lease.give_back()
            if problem is None:
                return Response({'error': NO_FRAMES}, status=status.HTTP_404_NOT_FOUND)
            return Response({'error': FRAME_MISSING.format(entry=problem)}, status=status.HTTP_409_CONFLICT)
        response = zip_response(entries, lease, name)
        return _busy() if response is None else response

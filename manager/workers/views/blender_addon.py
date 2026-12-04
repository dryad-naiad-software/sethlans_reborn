# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``GET /api/blender-addon/``: the Blender add-on zip (Blender add-on BA-MGR-9).

Session auth only, staff that is not a worker (``IsAdminNotWorker``): a
client token or a worker token cannot use it.  The zip is built from the
add-on source shipped with the manager (``shared.blender_addon_build``) at
the first request and kept in memory for the life of the process, one entry
per version.  A failed build is never kept:

- the source is not part of this install: 503;
- ``get_version()`` is not plain ``MAJOR.MINOR.PATCH`` (for example the
  ``0.0.0+unknown`` fallback): 503;
- a broken source (a link, a bad version line) raises: 500, logged.
"""

import logging
import threading

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from shared.blender_addon_build import AddonSourceMissing, AddonVersionInvalid, build_addon_zip
from shared.version import get_version

from ..permissions import IsAdminNotWorker
from ..serializers.client_tokens import DetailSerializer

logger = logging.getLogger(__name__)

SOURCE_MISSING = "The Blender add-on is not part of this install."
VERSION_UNKNOWN = "The add-on version is unknown."

# version -> zip bytes.  The lock makes one build per version even when
# several Waitress threads ask at once; failures are not stored.
_zips = {}
_zips_lock = threading.Lock()


def reset_addon_cache():
    """Forget every built zip (for tests; the next request builds again)."""
    with _zips_lock:
        _zips.clear()


def addon_zip(version):
    """The add-on zip for ``version``, built once per process.

    Raises:
        AddonSourceMissing, AddonVersionInvalid, AddonSourceInvalid: from
            ``build_addon_zip``; nothing is stored then.
    """
    with _zips_lock:
        data = _zips.get(version)
        if data is None:
            data = build_addon_zip(version)
            _zips[version] = data
            logger.info("Blender add-on zip %s built (%d bytes)", version, len(data))
        return data


class JsonAnswersNegotiation(DefaultContentNegotiation):
    """Every DRF answer of this view is JSON, whatever ``Accept`` says.

    A browser download sends ``Accept: text/html,...`` and a client may send
    ``Accept: application/zip``: neither may turn a 403 or 503 into the
    Browsable API page or a 406.  The 200 is a plain ``HttpResponse`` and is
    not rendered at all.
    """

    def select_renderer(self, request, renderers, format_suffix=None):
        return renderers[0], renderers[0].media_type


class BlenderAddonView(APIView):
    """Serve the add-on zip as an attachment (BA-MGR-9)."""

    authentication_classes = [SessionAuthentication]
    permission_classes = [IsAdminNotWorker]
    renderer_classes = [JSONRenderer]
    content_negotiation_class = JsonAnswersNegotiation

    @extend_schema(
        tags=['Management UI'],
        responses={(200, 'application/zip'): OpenApiTypes.BINARY, 503: DetailSerializer},
        description=(
            "Download the Blender add-on (install it in Blender with Install from Disk). "
            "Built from the add-on source shipped with this manager, so it has the manager's version."
        ),
    )
    def get(self, request):
        version = get_version()
        try:
            data = addon_zip(version)
        except AddonSourceMissing:
            logger.warning("Blender add-on download refused: the add-on source is not part of this install")
            return Response({"detail": SOURCE_MISSING}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except AddonVersionInvalid:
            logger.warning("Blender add-on download refused: version %r is not MAJOR.MINOR.PATCH", version)
            return Response({"detail": VERSION_UNKNOWN}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        response = HttpResponse(data, content_type='application/zip')
        response['Content-Disposition'] = f'attachment; filename="sethlans-{version}.zip"'
        response['Content-Length'] = str(len(data))
        return response


blender_addon_view = BlenderAddonView.as_view()

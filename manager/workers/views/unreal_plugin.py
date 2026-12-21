# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Unreal plugin downloads (UP-MGR-7, UP-MGR-8).

``GET /api/unreal-plugin/`` lists every supported engine series and platform and whether its zip is ready;
``GET /api/unreal-plugin/<series>/<os>/`` serves one zip. Session auth, any person (``IsPerson``; the zip
needs the Unreal tick), as the Blender add-on download. The zip is assembled from the shipped plugin source
and a pinned prebuilt build, once per
series and platform (``shared.unreal_plugin_build.cache``), into the manager's data folder, and streamed from
there. A plugin version that is not plain ``MAJOR.MINOR.PATCH`` is a 503 on both views.
"""

import logging

from django.http import FileResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from shared.blender_addon_build import AddonVersionInvalid, check_version
from shared.unreal_plugin_build import PLATFORMS, cache, readiness
from shared.version import get_version

from ..permissions import IsPerson
from ..serializers.client_tokens import DetailSerializer
from ..session_auth import BrowserSessionAuthentication
from ..unreal_gate import require_unreal

logger = logging.getLogger(__name__)

VERSION_UNKNOWN = "The plugin version is unknown."
BAD_BUILD = readiness.BAD_BUILD


class JsonAnswersNegotiation(DefaultContentNegotiation):
    """Every DRF answer of these views is JSON, whatever ``Accept`` or ``?format=`` says."""

    def select_renderer(self, request, renderers, format_suffix=None):
        return renderers[0], renderers[0].media_type


class UnrealPluginBase(APIView):
    authentication_classes = [BrowserSessionAuthentication]
    permission_classes = [IsPerson]
    renderer_classes = [JSONRenderer]
    content_negotiation_class = JsonAnswersNegotiation

    def _version(self):
        """The plugin version, or ``None`` when it is not plain semver (the caller answers 503)."""
        version = get_version()
        try:
            return check_version(version)
        except AddonVersionInvalid:
            logger.warning("Unreal plugin download refused: version %r is not MAJOR.MINOR.PATCH", version)
            return None


def _unknown_version():
    return Response({"detail": VERSION_UNKNOWN}, status=status.HTTP_503_SERVICE_UNAVAILABLE)


def _build_row(series, version, os_name, platform):
    row = {"os": os_name, "platform": platform, "ready": False, "reason": None,
           "file_name": None, "size": None, "sha256": None}
    try:
        cached, ready = cache.lookup(series, platform, version)
    except Exception:  # noqa: BLE001 - a failed assembly must not take the whole list down
        logger.exception("Unreal plugin %s %s: the zip could not be built", series, platform)
        row["reason"] = BAD_BUILD
        return row
    if cached is None:
        row["reason"] = ready.reason
        return row
    row.update(ready=True, file_name=f"SethlansUnreal-{version}-UE{series}-{platform}.zip",
               size=cached.size, sha256=cached.sha256)
    return row


class UnrealPluginListView(UnrealPluginBase):
    """List the plugin zips per engine series and platform (UP-MGR-7)."""

    @extend_schema(
        tags=['Management UI'],
        operation_id='unreal_plugin_list',
        responses={200: OpenApiTypes.OBJECT, 503: DetailSerializer},
        description="List the Unreal plugin downloads: one entry per engine series, one build per platform.",
    )
    def get(self, request):
        version = self._version()
        if version is None:
            return _unknown_version()
        engines = [
            {"engine": series,
             "builds": [_build_row(series, version, os_name, platform) for os_name, platform, _ in PLATFORMS]}
            for series in readiness.series_names()
        ]
        return Response({"version": version, "engines": engines})


class UnrealPluginDownloadView(UnrealPluginBase):
    """Serve one plugin zip as an attachment (UP-MGR-8)."""

    @extend_schema(
        tags=['Management UI'],
        operation_id='unreal_plugin_download',
        responses={(200, 'application/zip'): OpenApiTypes.BINARY, 404: DetailSerializer, 503: DetailSerializer},
        description="Download the Unreal plugin zip for an engine series and operating system.",
    )
    def get(self, request, series, os):
        require_unreal(request)  # UR-DO-4: the plugin is for people an admin has allowed to send Unreal work
        version = self._version()
        if version is None:
            return _unknown_version()
        platform, display = next((p, d) for name, p, d in PLATFORMS if name == os)
        response = None
        try:
            cached = cache.get(series, platform, version)
            if cached is not None:
                response = FileResponse(open(cached.path, 'rb'), content_type='application/zip', as_attachment=True,
                                        filename=f"SethlansUnreal-{version}-UE{series}-{platform}.zip")
                response['Content-Length'] = str(cached.size)
        except Exception:  # noqa: BLE001 - a failed assembly or a file that cannot be opened answers as not built
            logger.exception("Unreal plugin %s %s: the zip could not be served", series, platform)
        if response is None:
            return Response(
                {"detail": f"The Unreal plugin is not built for {display} with this manager version yet."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return response

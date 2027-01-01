# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``POST /api/assets/{id}/release-hold/``: an admin lets a version that stopped graphics cards go on (#785)."""

from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response

from sethlans_manager.parsers import FiniteJSONParser

from ..permissions import IsAdmin
from ..serializers.client_tokens import DetailSerializer
from ..services import card_hold

NOT_HELD = "This version is not stopped."
# The machines keep their own marks (the worker's ``refused_projects``), so an admin has to know the second half.
RELEASED = ("This version goes on. A machine whose graphics card it stopped takes no work of it until the worker on "
            "that machine is restarted.")


class AssetCardHoldMixin:
    """``release-hold/`` for ``AssetViewSet``."""

    @extend_schema(tags=['Management UI'], request=None, responses={
        200: OpenApiResponse(DetailSerializer, description='The version goes on; what is left to do on the machines.'),
        403: OpenApiResponse(DetailSerializer, description='Only an admin lets a version go on.'),
        404: OpenApiResponse(DetailSerializer, description='No such asset.'),
        409: OpenApiResponse(description='{"error": "This version is not stopped."}'),
    })
    @action(detail=True, methods=['post'], url_path='release-hold', parser_classes=[FiniteJSONParser],
            permission_classes=[IsAdmin])
    def release_hold(self, request, pk=None):
        """Give out the jobs of a version again that was stopped because it made graphics cards stop answering."""
        if not card_hold.lift(self.get_object().pk):
            return Response({'error': NOT_HELD}, status=status.HTTP_409_CONFLICT)
        return Response({'detail': RELEASED})

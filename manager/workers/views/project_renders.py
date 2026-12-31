# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The renders of one project, and the pictures of one of them (#867)."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from .. import roles
from ..constants_project_cards import RenderKind
from ..serializers.project_renders import (
    ProjectRendersQuerySerializer, ProjectRendersSerializer, RenderPicturesQuerySerializer, RenderPicturesSerializer,
)
from ..services.project_renders import renders_of
from ..services.render_actions import Caller
from ..services.render_pictures import find_render, pictures_of

_KINDS = '|'.join(RenderKind.values)


class ProjectRendersMixin:
    """``renders/`` and ``renders/<kind>/<id>/pictures/`` for ``ProjectViewSet``."""

    def _limit(self, query_class):
        query = query_class(data=self.request.query_params)
        query.is_valid(raise_exception=True)
        return query.validated_data['limit']

    @extend_schema(tags=['Management UI'], parameters=[ProjectRendersQuerySerializer], responses={
        200: ProjectRendersSerializer, 400: OpenApiResponse(description='A wrong limit.'),
        404: OpenApiResponse(description='No such project.')})
    @action(detail=True, methods=['get'], url_path='renders')
    def renders(self, request, pk=None):
        """Every render of the project in one shape: animations, tiled images, single images, Unreal sequences.

        The current render of the project's card comes first, then the newest ones.
        """
        project = self.get_object()
        count, renders = renders_of(project, self._limit(ProjectRendersQuerySerializer), Caller.of(request.user),
                                    with_machines=roles.sees_machines(request.user))
        return Response(ProjectRendersSerializer(
            {'count': count, 'results': renders}, context=self.get_serializer_context()).data)

    @extend_schema(
        tags=['Management UI'],
        parameters=[
            OpenApiParameter('kind', OpenApiTypes.STR, OpenApiParameter.PATH, enum=RenderKind.values,
                             description="The kind of the render, as in the list."),
            OpenApiParameter('render_id', OpenApiTypes.STR, OpenApiParameter.PATH,
                             description="The id of the render, as in the list."),
            RenderPicturesQuerySerializer,
        ],
        responses={200: RenderPicturesSerializer, 400: OpenApiResponse(description='A wrong limit.'),
                   404: OpenApiResponse(description='No such project, or no such render in it.')})
    @action(detail=True, methods=['get'], url_path=rf'renders/(?P<kind>{_KINDS})/(?P<render_id>[0-9a-f-]{{1,36}})/pictures')
    def render_pictures(self, request, pk=None, kind=None, render_id=None):
        """A few finished pictures of one render, evenly chosen, for a strip."""
        project, limit = self.get_object(), self._limit(RenderPicturesQuerySerializer)
        row = find_render(project.pk, kind, render_id)
        if row is None:
            raise NotFound()
        return Response(RenderPicturesSerializer(
            pictures_of(kind, row, limit), context=self.get_serializer_context()).data)

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The renders of one project, the pictures of one of them (#867), also larger ones (#873), and its pieces (#875)."""

from django.http import HttpResponse
from django.utils.cache import get_conditional_response
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.reverse import reverse

from .. import roles
from ..constants_project_cards import RenderKind
from ..serializers.client_tokens import DetailSerializer
from ..serializers.project_renders import (
    ProjectRendersQuerySerializer, ProjectRendersSerializer, RenderPicturesQuerySerializer, RenderPicturesSerializer,
    RenderPiecesQuerySerializer, RenderPiecesSerializer,
)
from ..services import large_pictures
from ..services.project_cards import queue_is_paused
from ..services.project_renders import renders_of
from ..services.render_actions import Caller
from ..services.render_pictures import find_render, picture_file, pictures_of
from ..services.render_pieces import KINDS as PIECE_KINDS
from ..services.render_pieces import pieces_of
from .blender_addon import JsonAnswersNegotiation


def _address(kinds):
    return rf"renders/(?P<kind>{'|'.join(kinds)})/(?P<render_id>[0-9a-f-]{{1,36}})"


_PICTURES = f'{_address(RenderKind.values)}/pictures'
_RENDER_ID = OpenApiParameter(
    'render_id', OpenApiTypes.STR, OpenApiParameter.PATH, description="The id of the render, as in the list.")
_RENDER_PARAMETERS = [
    OpenApiParameter('kind', OpenApiTypes.STR, OpenApiParameter.PATH, enum=RenderKind.values,
                     description="The kind of the render, as in the list."),
    _RENDER_ID,
]
_PIECE_PARAMETERS = [
    OpenApiParameter('kind', OpenApiTypes.STR, OpenApiParameter.PATH, enum=[str(kind) for kind in PIECE_KINDS],
                     description="The kind of the render, as in the list; the others have no such pieces."),
    _RENDER_ID,
]
_NO_LARGE = "There is no large picture of this."
_BUSY = "Another picture is being made; ask again in a moment."


class ProjectRendersMixin:
    """``renders/`` and, below ``renders/<kind>/<id>/``, ``pictures/``, ``pictures/<picture id>/large/`` and ``pieces/``."""

    def _query(self, query_class):
        query = query_class(data=self.request.query_params)
        query.is_valid(raise_exception=True)
        return query.validated_data

    def _limit(self, query_class):
        return self._query(query_class)['limit']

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
        parameters=[*_RENDER_PARAMETERS, RenderPicturesQuerySerializer],
        responses={200: RenderPicturesSerializer, 400: OpenApiResponse(description='A wrong limit.'),
                   404: OpenApiResponse(description='No such project, or no such render in it.')})
    @action(detail=True, methods=['get'], url_path=_PICTURES)
    def render_pictures(self, request, pk=None, kind=None, render_id=None):
        """A few finished pictures of one render, evenly chosen, for a strip."""
        project, limit = self.get_object(), self._limit(RenderPicturesQuerySerializer)
        row = find_render(project.pk, kind, render_id)
        if row is None:
            raise NotFound()

        def large_address(picture_id):
            return reverse('project-render-large-picture', request=request, kwargs={
                'pk': project.pk, 'kind': kind, 'render_id': row['pk'], 'picture_id': picture_id})
        return Response(RenderPicturesSerializer(
            pictures_of(kind, row, limit),
            context={**self.get_serializer_context(), 'large_address': large_address}).data)

    @extend_schema(
        tags=['Management UI'],
        parameters=[*_PIECE_PARAMETERS, RenderPiecesQuerySerializer],
        responses={200: RenderPiecesSerializer, 400: OpenApiResponse(description='A wrong limit, offset or state.'),
                   404: OpenApiResponse(description='No such project, or no such animation or tiled image in it.')})
    @action(detail=True, methods=['get'], url_path=f'{_address(PIECE_KINDS)}/pieces')
    def render_pieces(self, request, pk=None, kind=None, render_id=None):
        """The single frames or tiles of one render, a page at a time; also only the failed ones."""
        project, query = self.get_object(), self._query(RenderPiecesQuerySerializer)
        row = find_render(project.pk, kind, render_id)
        if row is None:
            raise NotFound()
        count, pieces = pieces_of(
            kind, row, query['offset'], query['limit'], failed_only='state' in query,
            held_back=project.is_paused or queue_is_paused(), caller=Caller.of(request.user),
            with_machines=roles.sees_machines(request.user))
        return Response(RenderPiecesSerializer(
            {'count': count, 'results': pieces}, context=self.get_serializer_context()).data)

    @extend_schema(
        tags=['Management UI'],
        parameters=[
            *_RENDER_PARAMETERS,
            OpenApiParameter('picture_id', OpenApiTypes.STR, OpenApiParameter.PATH,
                             description="Which picture of the render: part of the address its strip gives."),
            OpenApiParameter('ETag', OpenApiTypes.STR, OpenApiParameter.HEADER, response=[200, 304],
                             description="Names this state of the picture; sent back as If-None-Match."),
            OpenApiParameter('Retry-After', OpenApiTypes.INT, OpenApiParameter.HEADER, response=[503],
                             description="Seconds to wait before asking again."),
        ],
        responses={
            (200, 'image/jpeg'): OpenApiTypes.BINARY,
            304: OpenApiResponse(description='The caller has it already.'),
            404: OpenApiResponse(DetailSerializer, description='No such picture, or none that a large one can be made of.'),
            503: OpenApiResponse(DetailSerializer, description='Another picture is being made.')})
    @action(detail=True, methods=['get'], url_path=rf'{_PICTURES}/(?P<picture_id>[0-9a-f-]{{1,36}})/large',
            content_negotiation_class=JsonAnswersNegotiation)
    def render_large_picture(self, request, pk=None, kind=None, render_id=None, picture_id=None):
        """A finished picture as a JPEG of at most 1280 pixels, made when it is asked for.

        Transparent parts are grey; the full-size picture itself is ``image`` of the strip.
        """
        project = self.get_object()

        def stored():
            row = find_render(project.pk, kind, render_id)
            return None if row is None else picture_file(kind, row, picture_id)
        response = _large_picture(request, stored)
        response['Cache-Control'] = 'private, no-cache'  # as /media/: a browser asks again each time
        return response


def _etag(key):
    return f'"{key}"'


def _large_picture(request, stored):
    """The answer for the result file ``stored()`` gives; it is asked for again after the picture was made."""
    try:
        file = stored()
        if file is not None and large_pictures.can_make(file):
            unchanged = get_conditional_response(request, etag=_etag(large_pictures.current_key(file)))
            if unchanged is not None:
                return unchanged
            made = large_pictures.picture_of(file)
            now = stored() if made is not None else None  # it may have been deleted or rendered again meanwhile
            if now is not None:
                if now != file or large_pictures.current_key(now) != made[0]:
                    raise large_pictures.Busy
                return HttpResponse(made[1], content_type='image/jpeg', headers={'ETag': _etag(made[0])})
    except large_pictures.Busy:
        return Response({'detail': _BUSY}, status=503, headers={'Retry-After': str(large_pictures.WAIT_SECONDS)})
    return Response({'detail': _NO_LARGE}, status=404)

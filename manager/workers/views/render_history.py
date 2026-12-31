# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``GET /api/render-history/``: what the farm rendered, one row for each try that ended (#885)."""

from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from .. import roles
from ..models import RenderRecord
from ..ownership import visible_to
from ..permissions import IsPerson
from ..serializers.render_history import RenderHistoryQuerySerializer, RenderHistorySerializer
from ..services.render_history import filtered, page_of, period_start
from ..services.render_records import RECORDS_KEPT_DAYS


@extend_schema(tags=['Management UI'], parameters=[RenderHistoryQuerySerializer], responses={
    200: RenderHistorySerializer,
    400: OpenApiResponse(description='A wrong value, a project or machine that does not exist, or a machine asked '
                                     'for by a user who is not an admin.')})
@api_view(['GET'])
@permission_classes([IsPerson])
def render_history(request):
    """The tries that ended, newest first: an admin's of every project, a user's of their own existing projects."""
    context = {'request': request}
    query = RenderHistoryQuerySerializer(data=request.query_params, context=context)
    query.is_valid(raise_exception=True)
    wanted = query.validated_data
    with_machines, since = roles.sees_machines(request.user), period_start(wanted.get('since'))
    records = filtered(
        visible_to(RenderRecord.objects.all(), request), since, project=wanted.get('project'),
        worker_pk=wanted.get('machine'), result=wanted.get('result'), search=wanted.get('search', ''),
        with_machines=with_machines)
    entries, following = page_of(records, wanted.get('cursor'), wanted['limit'], with_machines)
    return Response(RenderHistorySerializer(
        {'since': since, 'kept_days': RECORDS_KEPT_DAYS, 'next': following, 'results': entries}, context=context).data)

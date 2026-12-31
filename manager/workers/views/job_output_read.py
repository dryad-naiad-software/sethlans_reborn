# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``GET /api/jobs/{id}/last-output/``: what the last try of a job wrote, for admins (#889)."""

from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.decorators import action
from rest_framework.response import Response

from .. import roles
from ..refusals import Refusal
from ..serializers.job_output import JobLastOutputSerializer
from ..services.job_output import stored_output

CODE = 'admin_only'
DETAIL = "Only an admin can read the output of a render."


class JobOutputReadMixin:
    """Adds ``last_output`` to ``JobViewSet``."""

    @extend_schema(tags=['Management UI'], responses={
        200: JobLastOutputSerializer,
        403: OpenApiResponse(description='{"code": "admin_only", "detail": "..."} for the owner of the job.'),
        404: OpenApiResponse(description='No such job, or one of somebody else.')})
    @action(detail=True, methods=['get'], url_path='last-output')
    def last_output(self, request, pk=None):
        """The output of the job's last finished try, masked, with the machine and the try it comes from.

        Admins only: it tells about machines.  A person gets 404 for somebody else's job, as everywhere.
        """
        job = self.get_object()
        if not roles.is_admin(request.user):
            raise Refusal(403, CODE, DETAIL)
        response = Response(JobLastOutputSerializer(stored_output(job)).data)
        response['Cache-Control'] = 'private, no-store'
        return response

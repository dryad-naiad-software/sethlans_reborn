# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Project pause and resume (PP-2).

One conditional ``UPDATE`` each, no row lock: running jobs are untouched,
and the poll and the claim read the flag (PP-3, PP-4).
"""

from django.utils import timezone
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from ..models import Project
from ..serializers.unreal_measurement import ProjectDetailSerializer
from ..unreal_gate import require_unreal_for

_RESPONSES = {
    200: OpenApiResponse(response=ProjectDetailSerializer, description='The project, as the detail view shows it.'),
    404: OpenApiResponse(description='No such project.'),
    409: OpenApiResponse(description='{"error": "Project is already paused."} or {"error": "Project is not paused."}'),
}


class ProjectPauseActionsMixin:
    """``pause/`` and ``unpause/`` for ``ProjectViewSet``."""

    def _set_paused(self, paused):
        """Flip the flag once; ``Response`` on a 409, else the 200 with the project."""
        project = self.get_object()  # 404 for no such project, and the permission checks
        if not paused:
            require_unreal_for(self.request, project.renderer)  # UR-DO-4: unpausing Unreal work needs the tick
        changed = Project.objects.filter(pk=project.pk, is_paused=not paused).update(
            is_paused=paused, pause_changed_at=timezone.now(),
        )
        if not changed:
            message = 'Project is already paused.' if paused else 'Project is not paused.'
            return Response({'error': message}, status=status.HTTP_409_CONFLICT)
        project = self.get_queryset().filter(pk=project.pk).first()
        if project is None:  # deleted since the update
            raise NotFound()
        return Response(self.get_serializer(project).data)

    @extend_schema(tags=['Management UI'], request=None, responses=_RESPONSES)
    @action(detail=True, methods=['post'])
    def pause(self, request, pk=None):
        """PP-2: stop offering the project's QUEUED jobs; running jobs finish."""
        return self._set_paused(True)

    @extend_schema(tags=['Management UI'], request=None, responses=_RESPONSES)
    @action(detail=True, methods=['post'])
    def unpause(self, request, pk=None):
        """PP-2: offer the project's QUEUED jobs again (a job paused on its own stays paused)."""
        return self._set_paused(False)

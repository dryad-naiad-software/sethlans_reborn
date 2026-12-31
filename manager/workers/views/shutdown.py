# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
"Shut down" in the web app, for admins (#887).

``GET`` says whether it can work here, ``POST`` does it. It cannot work in
the manager's container: its restart policy would start it again.
"""

import logging

from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from shared.manager_shutdown import in_container

from ..permissions import IsAdmin
from ..refusals import Refusal

logger = logging.getLogger(__name__)

IN_DOCKER = ('Sethlans runs in Docker here, which would start it again. To stop it, run "docker compose stop" '
             "on the manager's computer, in the folder of its compose file.")


@extend_schema(
    methods=['GET'], tags=['System'],
    description='Whether Sethlans can be shut down from the web app.',
    responses=inline_serializer('ShutdownInfo', {
        'available': serializers.BooleanField(help_text='False in Docker, where the container has to be stopped.')}),
)
@extend_schema(
    methods=['POST'], tags=['System'], request=None,
    responses=inline_serializer('ShutdownStarted', {'status': serializers.CharField()}),
)
@api_view(['GET', 'POST'])
@permission_classes([IsAdmin])
def shutdown_view(request):
    """
    Stop Sethlans on the manager's computer until a person starts it again.

    The answer comes first; then the manager stops in order. An installed
    Sethlans stops this computer's worker as well, which hands its render
    back. In Docker this is refused (409 ``runs_in_docker``).
    """
    if request.method == 'GET':
        return Response({'available': not in_container()})
    if in_container():
        raise Refusal(409, 'runs_in_docker', IN_DOCKER)
    logger.info("Shutdown requested by user '%s'.", request.user.username)
    from sethlans_manager import shutdown_request, waitress_launcher
    shutdown_request.ask(waitress_launcher.stop_asked)
    return Response({'status': 'shutting_down'})

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``/api/auth/second-step/``: what a person sees of their own second step, and forgetting a computer."""

from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from ..models import SecondStep
from ..permissions import IsPerson
from ..services.second_step import backup_codes, known_computers
from ..services.second_step.session_mark import mark_of
from ..session_auth import BrowserSessionAuthentication
from .auth_schema import CodedRefusal
from .auth_second_step_schema import SecondStepState


def _state(request) -> dict:
    user = request.user
    turned_on_at = SecondStep.objects.filter(user_id=user.pk).values_list('turned_on_at', flat=True).first()
    if turned_on_at is None:
        return {'on': False, 'turned_on_at': None, 'backup_codes_left': 0, 'computers': []}
    return {
        'on': True, 'turned_on_at': turned_on_at, 'backup_codes_left': backup_codes.count_left(user.pk),
        'computers': known_computers.listed(user, mark_of(user), request.session.get(known_computers.SESSION_KEY)),
    }


@extend_schema(
    tags=['Auth'],
    responses={200: SecondStepState, 401: OpenApiResponse(description="Not signed in."), 403: CodedRefusal},
    description="The signed-in user's own second step: on or off, paper codes left, remembered computers. Session only.",
)
@api_view(['GET'])
@authentication_classes([BrowserSessionAuthentication])
@permission_classes([IsPerson])
def second_step_view(request):
    """The state for the Account page; no secret, code or hash is in it."""
    response = Response(SecondStepState(_state(request)).data)
    response['Cache-Control'] = 'private, no-store'
    return response


@extend_schema(
    tags=['Auth'], request=None,
    responses={
        204: OpenApiResponse(description="Forgotten; a running session there goes on."),
        401: OpenApiResponse(description="Not signed in."), 403: CodedRefusal, 404: CodedRefusal, 409: CodedRefusal,
    },
    description="Ask for the code again on one remembered computer of one's own. Session only (CSRF token required).",
)
@api_view(['DELETE'])
@authentication_classes([BrowserSessionAuthentication])
@permission_classes([IsPerson])
def known_computer_view(request, pk):
    """Forget one; another person's answers as a missing one."""
    known_computers.forget(request.user.pk, request.session.session_key, pk)
    return Response(status=204)

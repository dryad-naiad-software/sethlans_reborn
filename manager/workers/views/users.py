# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``/api/users/``: an admin lists, makes, changes and deletes accounts (UR-MG-1 to UR-MG-5). Admin session only."""
from django.contrib.auth.hashers import make_password
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from rest_framework.response import Response

from sethlans_manager.parsers import FiniteJSONParser

from ..permissions import IsAdminSession
from ..serializers.users import ChangeUserRequest, CreateUserRequest, MovedProjectsResponse, UserRow
from ..services import account_admin
from ..services.account_list import one_row, user_row, user_rows
from ..session_auth import BrowserSessionAuthentication
from .auth_schema import CodedRefusal

ADMIN_ONLY = (authentication_classes([BrowserSessionAuthentication]), permission_classes([IsAdminSession]),
              parser_classes([FiniteJSONParser]))
REFUSALS = {403: CodedRefusal, 404: CodedRefusal, 409: CodedRefusal}


def admin_session_view(methods):
    """``api_view`` for an admin-session-only, JSON-only view."""
    def wrap(func):
        for decorator in reversed(ADMIN_ONLY):
            func = decorator(func)
        return api_view(methods)(func)
    return wrap


@extend_schema(tags=['Management UI'], methods=['GET'], responses=UserRow(many=True))
@extend_schema(
    tags=['Management UI'], methods=['POST'], request=CreateUserRequest,
    responses={201: UserRow, 400: OpenApiResponse(description="Field errors, or an unknown key."), **REFUSALS},
    description="Makes an approved account that must change its password at its first sign in.",
)
@admin_session_view(['GET', 'POST'])
def users_view(request):
    """List every account that is not a worker's, or make one."""
    if request.method == 'GET':
        return Response([user_row(user) for user in user_rows()])
    body = CreateUserRequest(data=request.data)
    body.is_valid(raise_exception=True)
    user = account_admin.create_user(request.user, body.validated_data, make_password(body.validated_data['password']))
    return Response(one_row(user.pk), status=201)


@extend_schema(
    tags=['Management UI'], methods=['PATCH'], request=ChangeUserRequest,
    responses={200: UserRow, 400: OpenApiResponse(description="Field errors, or an unknown key."), **REFUSALS},
    description="Email, role, active flag or Unreal tick. 409: pending, last admin, or your own account.",
)
@extend_schema(
    tags=['Management UI'], methods=['DELETE'], responses={200: MovedProjectsResponse, **REFUSALS},
    description="Deletes the account; its projects move to the deleting admin (a taken name gets the username).",
)
@admin_session_view(['PATCH', 'DELETE'])
def user_detail_view(request, pk):
    """Change or delete one account."""
    if request.method == 'DELETE':
        return Response({'moved_projects': account_admin.delete_user(request.user, pk)})
    body = ChangeUserRequest(data=request.data)
    body.is_valid(raise_exception=True)
    account_admin.change_user(request.user, pk, body.validated_data)
    return Response(one_row(pk))

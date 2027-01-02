# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``/api/users/<id>/approve|reject|reset-password|second-step-off/`` (UR-MG-3). Admin session only."""
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from sethlans_manager.password_rules import password_problems

from ..refusals import Refusal
from ..serializers.users import ResetPasswordRequest, UserRow
from ..services import account_admin
from ..services.account_list import one_row
from ..services.account_locks import NOT_FOUND_TEXT
from .users import REFUSALS, admin_session_view


@extend_schema(tags=['Management UI'], request=None, responses={200: UserRow, **REFUSALS},
               description="Lets a pending account in. Nothing changes for one that is approved already.")
@admin_session_view(['POST'])
def approve_user_view(request, pk):
    account_admin.approve_user(request.user, pk)
    return Response(one_row(pk))


@extend_schema(tags=['Management UI'], request=None,
               responses={204: OpenApiResponse(description="Rejected and deleted."), **REFUSALS},
               description="Deletes an account that is still pending; 409 for any other.")
@admin_session_view(['POST'])
def reject_user_view(request, pk):
    account_admin.reject_user(request.user, pk)
    return Response(status=204)


@extend_schema(tags=['Management UI'], request=ResetPasswordRequest,
               responses={200: UserRow, 400: OpenApiResponse(description="Password errors."), **REFUSALS},
               description="Sets a new password the person must change at the next sign in, and disconnects "
                           "their computers (client tokens and unused pairing codes). A phone code stays on, and remembered "
                           "computers are forgotten. 409 for your own account: that password is changed through "
                           "auth/password/.")
@admin_session_view(['POST'])
def reset_password_view(request, pk):
    body = ResetPasswordRequest(data=request.data)
    body.is_valid(raise_exception=True)
    target = get_user_model().objects.filter(pk=pk, worker_profile__isnull=True).values('username', 'email').first()
    if target is None:
        raise Refusal(404, 'not_found', NOT_FOUND_TEXT)
    password = body.validated_data['password']
    problems = password_problems(password, target['username'], target['email'])
    if problems:
        raise serializers.ValidationError({'password': problems})
    account_admin.reset_password(request.user, pk, make_password(password))
    return Response(one_row(pk))


@extend_schema(tags=['Management UI'], request=None, responses={200: UserRow, **REFUSALS},
               description="Turns the phone code of an account off, for somebody who lost their phone. They sign in "
                           "with the password alone and are signed out everywhere. Nothing changes when it is off "
                           "already. 409 for your own account.")
@admin_session_view(['POST'])
def second_step_off_view(request, pk):
    account_admin.turn_off_second_step(request.user, pk)
    return Response(one_row(pk))

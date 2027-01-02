# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The accounts list (UR-MG-1): every user that is not a worker's service user, with its counts as subqueries."""
from django.contrib.auth import get_user_model
from django.db.models import BigIntegerField, Count, Exists, IntegerField, OuterRef, Subquery, Sum
from django.db.models.functions import Coalesce

from ..models import AccountApproval, Asset, Project, SecondStep, Worker


def user_rows():
    """Users without workers, with ``project_count``, ``scene_bytes`` and ``second_step_on`` (the secret stays out)."""
    projects = (Project.objects.filter(owner=OuterRef('pk')).order_by().values('owner')
                .annotate(n=Count('pk')).values('n'))
    scenes = (Asset.objects.filter(project__owner=OuterRef('pk')).order_by().values('project__owner')
              .annotate(n=Sum('scene_size')).values('n'))
    return (
        get_user_model().objects.filter(~Exists(Worker.objects.filter(user_id=OuterRef('pk'))))
        .select_related('account')
        .annotate(project_count=Coalesce(Subquery(projects, output_field=IntegerField()), 0),
                  scene_bytes=Coalesce(Subquery(scenes, output_field=BigIntegerField()), 0),
                  second_step_on=Exists(SecondStep.objects.filter(user_id=OuterRef('pk'))))
        .order_by('pk'))


def user_row(user) -> dict:
    """One answer row of an annotated user."""
    account = getattr(user, 'account', None)
    if account is not None and account.approval == AccountApproval.PENDING:
        state = 'pending'
    else:
        state = 'active' if user.is_active else 'deactivated'
    return {
        'id': user.pk, 'username': user.username, 'email': user.email,
        'role': 'admin' if user.is_staff else 'user', 'state': state,
        'may_send_unreal': bool(account and account.may_send_unreal),
        'second_step': user.second_step_on,
        'created_at': account.created_at if account else user.date_joined,
        'last_login': user.last_login, 'project_count': user.project_count, 'scene_bytes': user.scene_bytes,
    }


def one_row(pk) -> dict:
    """The answer row of one user."""
    return user_row(user_rows().get(pk=pk))

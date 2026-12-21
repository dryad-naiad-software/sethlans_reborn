# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-AC-2: one table of every kind of account against both role functions."""
import pytest
from django.contrib.auth.models import AnonymousUser

from workers import roles
from workers.models import AccountApproval
from workers.permissions import IsAdmin, IsPerson

from .helpers import make_user, make_worker_user

pytestmark = pytest.mark.django_db

# (name, factory, is_admin, is_person)
KINDS = [
    ('active-admin', lambda: make_user('boss', staff=True), True, True),
    ('admin-without-account-row', lambda: make_user('fresh', staff=True, account=False), True, True),
    ('inactive-admin', lambda: make_user('gone', staff=True, active=False), False, False),
    ('approved-user', lambda: make_user('ann'), False, True),
    ('user-without-account-row', lambda: make_user('bob', account=False), False, False),
    ('pending-user', lambda: make_user('eve', active=False, approval=AccountApproval.PENDING), False, False),
    ('deactivated-user', lambda: make_user('dan', active=False), False, False),
    ('worker-service-user', lambda: make_worker_user(), False, False),
    ('worker-that-is-staff', lambda: make_worker_user(staff=True), False, False),
    ('worker-with-an-approved-account', lambda: make_worker_user(account=True), False, False),
    ('anonymous', lambda: AnonymousUser(), False, False),
]


@pytest.mark.parametrize('make, admin, person', [kind[1:] for kind in KINDS], ids=[kind[0] for kind in KINDS])
def test_every_kind_of_account(make, admin, person, rf):
    """UR-AC-2: is_admin is active + staff + no worker_profile; is_person adds approved users; the
    permission classes IsAdmin and IsPerson give the answer of roles, nothing else."""
    user = make()
    request = rf.get('/')
    request.user = user
    assert roles.is_admin(user) is admin
    assert roles.is_person(user) is person
    assert IsAdmin().has_permission(request, None) is admin
    assert IsPerson().has_permission(request, None) is person

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Migrations 0051 to 0053 (users and roles): the Account table and a nullable owner (UR-AC-1, UR-OW-1),
the data fill, and the unique rules per owner and per project (UR-OW-5).
"""
import pytest
from django.db import IntegrityError, connection, transaction

from .accounts.helpers import needs_case_distinct_usernames
from .migration_helpers import migrate_to, migrate_to_latest

BEFORE = [('workers', '0050_worker_software_version')]
TABLES = [('workers', '0051_account_project_owner')]
FILLED = [('workers', '0052_account_owner_fill')]
AFTER = [('workers', '0053_name_unique_per_owner')]


def _user(apps, username, **flags):
    return apps.get_model('auth', 'User').objects.create(username=username, password='x', **flags)


def _version(apps):
    return apps.get_model('workers', 'SupportedBlenderVersion').objects.get_or_create(
        series='4.2', defaults={'major': 4, 'minor': 2, 'resolved_version': '4.2.19', 'is_default': True})[0]


@pytest.fixture
def at_0050(transactional_db):
    """The database at 0050 with people, a worker's user and projects; back at the latest state afterwards."""
    try:
        apps = migrate_to(BEFORE)
        Worker = apps.get_model('workers', 'Worker')
        # pk order: a staff worker user first (never the owner), an inactive admin, then the admin that gets the projects
        service = _user(apps, 'worker_box', is_staff=True)
        Worker.objects.create(hostname='box', user=service)
        _user(apps, 'sleepy', is_staff=True, is_active=False)
        first = _user(apps, 'boss', is_staff=True)
        _user(apps, 'second', is_staff=True)
        _user(apps, 'Ann')
        apps.get_model('auth', 'User').objects.create(username='ghost', password='!unusable')
        _user(apps, 'Worker_Lookalike')
        version = _version(apps)
        Project = apps.get_model('workers', 'Project')
        Project.objects.create(name='Alpha', blender_version=version)
        Project.objects.create(name='Bravo', blender_version=version)
        yield apps, first
    finally:
        migrate_to_latest()


@pytest.mark.django_db(transaction=True)
class TestAccountMigrations:

    def test_0051_adds_the_table_and_a_null_owner(self, at_0050):
        """UR-AC-1, UR-OW-1: Account exists and every project has no owner yet."""
        apps = migrate_to(TABLES)
        assert apps.get_model('workers', 'Account').objects.count() == 0
        assert set(apps.get_model('workers', 'Project').objects.values_list('owner', flat=True)) == {None}

    def test_0052_fills_the_owner_and_makes_a_row_for_every_person(self, at_0050):
        """UR-AC-1: projects go to the lowest-pk active admin that is a person; workers and non-persons get no row."""
        _, first = at_0050
        apps = migrate_to(FILLED)
        owners = set(apps.get_model('workers', 'Project').objects.values_list('owner__username', flat=True))
        accounts = dict(apps.get_model('workers', 'Account').objects.values_list('user__username', 'username_key'))

        assert owners == {'boss'}
        assert set(accounts) == {'sleepy', 'boss', 'second', 'Ann'}
        assert accounts['Ann'] == 'ann'
        assert {a.approval for a in apps.get_model('workers', 'Account').objects.all()} == {'approved'}

    @needs_case_distinct_usernames
    def test_0052_gives_a_name_that_differs_only_by_case_its_own_key(self, at_0050):
        """UR-AC-4: older users 'Ann' and 'ann' each get a row; the later one's key is made unique with its pk."""
        apps, _ = at_0050
        later = _user(apps, 'ann')
        migrated = migrate_to(FILLED)
        accounts = dict(migrated.get_model('workers', 'Account').objects.values_list('user__username', 'username_key'))
        assert (accounts['Ann'], accounts['ann']) == ('ann', f'ann~{later.pk}')

    def test_0052_without_an_admin_leaves_the_owner_empty(self, at_0050):
        """With no active admin that is a person, projects stay without an owner (admin-only)."""
        apps, _ = at_0050
        apps.get_model('auth', 'User').objects.filter(is_staff=True, worker_profile__isnull=True).update(is_active=False)
        migrated = migrate_to(FILLED)
        assert set(migrated.get_model('workers', 'Project').objects.values_list('owner', flat=True)) == {None}

    def test_0053_makes_names_unique_per_owner_and_per_project(self, at_0050):
        """UR-OW-5: the farm-wide rules are gone; (owner, name) and (project, name) are unique."""
        apps = migrate_to(AFTER)
        User, Project, Asset = (apps.get_model('auth', 'User'), apps.get_model('workers', 'Project'),
                                apps.get_model('workers', 'Asset'))
        ann, bob = User.objects.get(username='Ann'), User.objects.get(username='second')
        version = _version(apps)
        mine = Project.objects.create(name='Charlie', owner=ann, blender_version=version)
        Project.objects.create(name='Charlie', owner=bob, blender_version=version)
        with pytest.raises(IntegrityError), transaction.atomic():
            Project.objects.create(name='Charlie', owner=ann, blender_version=version)
        other = Project.objects.create(name='Delta', owner=ann, blender_version=version)
        Asset.objects.create(project=mine, name='scene')
        Asset.objects.create(project=other, name='scene')
        with pytest.raises(IntegrityError), transaction.atomic():
            Asset.objects.create(project=mine, name='scene')
        with connection.cursor() as cursor:
            names = set(connection.introspection.get_constraints(cursor, 'workers_project'))
        assert 'project_name_per_owner' in names

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-OW-2: one scope. ``visible_to`` per kind of caller, and the lists of every owned model."""
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import AnonymousUser

from workers.models import Project
from workers.ownership import visible_to

from .helpers import make_project, make_user, make_worker_user

pytestmark = pytest.mark.django_db


def _request(user):
    return SimpleNamespace(user=user)


def test_visible_to_by_kind_of_caller(default_version):
    """UR-OW-2: admin everything; worker as today; person their own; anyone else nothing."""
    ann, bob = make_user('ann'), make_user('bob')
    mine, theirs = make_project(ann, 'AnnProject'), make_project(bob, 'BobProject')
    nobody = make_project(None, 'NoOwner')
    callers = {
        'admin': (make_user('boss', staff=True), {mine, theirs, nobody}),
        'worker': (make_worker_user(), {mine, theirs, nobody}),
        'person': (ann, {mine}),
        'no account': (make_user('plain', account=False), set()),
        'pending': (make_user('pend', approval='pending', active=False), set()),
        'deactivated': (make_user('gone', active=False), set()),
        'anonymous': (AnonymousUser(), set()),
        'none': (None, set()),
    }
    for name, (user, expected) in callers.items():
        assert set(visible_to(Project.objects.all(), _request(user))) == expected, name
    assert set(visible_to(Project.objects.all(), None)) == {mine, theirs, nobody}  # internal code: no request


def test_a_model_outside_the_table_is_closed_to_a_person(default_version):
    """UR-OW-2: a model nobody listed shows nothing to a person, and everything to an admin."""
    from workers.models import Worker
    make_worker_user()
    assert Worker.objects.count() == 1
    assert visible_to(Worker.objects.all(), _request(make_user('ann'))).count() == 0
    assert visible_to(Worker.objects.all(), _request(make_user('boss', staff=True))).count() == 1


LISTS = [('projects', 'project'), ('assets', 'asset'), ('jobs', 'job'), ('tiled-jobs', 'tiled'),
         ('animations', 'animation'), ('animation-videos', 'video')]


@pytest.mark.parametrize('url, kind', LISTS, ids=[url for url, _ in LISTS])
def test_each_list_shows_a_person_their_own_rows_and_an_admin_all(world, url, kind):
    """UR-OW-2: the mixin scopes list and detail of every owned model."""
    ann, bob = getattr(world.ann_rows, kind).pk, getattr(world.bob_rows, kind).pk

    def ids(client):
        body = client.get(f'/api/{url}/').json()
        return {str(row['id']) for row in (body['results'] if isinstance(body, dict) else body)}

    assert ids(world.ann) == {str(ann)}
    assert ids(world.bob) == {str(bob)}
    assert ids(world.admin) == {str(ann), str(bob)}
    assert world.admin.get(f'/api/{url}/{bob}/').status_code == 200


def test_a_person_with_no_owned_rows_sees_empty_lists(world):
    """UR-OW-2: a project with no owner is admin-only."""
    Project.objects.filter(pk=world.ann_rows.project.pk).update(owner=None)
    assert world.ann.get('/api/projects/').json() == []
    assert world.ann.get(f'/api/projects/{world.ann_rows.project.pk}/').status_code == 404
    assert world.admin.get(f'/api/projects/{world.ann_rows.project.pk}/').status_code == 200

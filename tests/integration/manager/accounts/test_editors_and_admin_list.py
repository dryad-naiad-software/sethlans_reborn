# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-ED-1..3 (connected editors for persons) and UR-DO-2 (what stays with admins)."""
import pytest

from workers.models import ClientToken, Job, Project

from .helpers import client_token_client
from .route_table import ROUTES

pytestmark = pytest.mark.django_db


def _tokens_of(client):
    response = client.get('/api/client-tokens/')
    assert response.status_code == 200, response.content
    return {row['id'] for row in response.json()}


def test_a_user_lists_and_revokes_their_own_computers_only(world):
    """UR-ED-2: own computers listed and revoked; another's token is a missing one; an admin sees and revokes all."""
    ann_token = client_token_client(world.users['ann'], 'blender')
    client_token_client(world.users['bob'], 'blender')
    ann_ids = set(ClientToken.objects.filter(user=world.users['ann']).values_list('pk', flat=True))
    bob_ids = set(ClientToken.objects.filter(user=world.users['bob']).values_list('pk', flat=True))
    assert _tokens_of(world.ann) == ann_ids and _tokens_of(world.bob) == bob_ids
    assert _tokens_of(world.admin) == ann_ids | bob_ids
    bobs = next(iter(bob_ids))
    assert world.ann.delete(f'/api/client-tokens/{bobs}/').status_code == 404
    assert ClientToken.objects.filter(pk=bobs).exists()
    assert world.ann.delete(f'/api/client-tokens/{next(iter(ann_ids))}/').status_code == 204
    assert ann_token.get('/api/client-tokens/me/').status_code == 401  # the revoked token is gone
    assert world.admin.delete(f'/api/client-tokens/{bobs}/').status_code == 204


def test_a_client_token_acts_as_its_user(world):
    """UR-ED-3: ownership and the scene scope apply to a token as to its user's session."""
    token = client_token_client(world.users['ann'], 'blender')
    created = token.post('/api/projects/', {'name': 'FromBlender'}, format='json')
    assert created.status_code == 201, created.content
    assert Project.objects.get(pk=created.json()['id']).owner == world.users['ann']
    names = {row['name'] for row in token.get('/api/projects/').json()}
    assert 'AnnProject' in names and 'BobProject' not in names
    body = {'name': 'TokenJob', 'output_file_pattern': '//o/f_####.png', 'start_frame': 1, 'end_frame': 1}
    refused = token.post('/api/jobs/', {**body, 'asset_id': world.ann_rows.asset.pk, 'priority': 2}, format='json')
    assert refused.status_code == 400  # the add-on's own key list has no priority; the limit holds either way
    other = token.post('/api/jobs/', {**body, 'asset_id': world.bob_rows.asset.pk}, format='json')
    assert other.status_code == 400
    assert not Job.objects.filter(name='TokenJob').exists()


ADMIN_ONLY_ROUTES = [
    ('workers', 'heartbeat/', 'GET'), ('worker action', 'heartbeat/<uuid>/accept/', 'POST'),
    ('enrollment key', 'auth/regenerate_enrollment_key/', 'POST'), ('notifications', 'notifications/', 'GET'),
    ('queue settings', 'queue-settings/', 'GET'), ('queue pause', 'queue-settings/pause/', 'POST'),
    ('add a Blender version', 'supported-versions/', 'POST'), ('change one', 'supported-versions/<pk>/', 'PATCH'),
    ('remove one', 'supported-versions/<pk>/', 'DELETE'), ('available series', 'supported-versions/available_series/', 'GET'),
    ('statistics', 'stats/', 'GET'), ('manager summary', 'manager/summary/', 'GET'), ('shutdown', 'system/shutdown/', 'POST'),
    ('set the share', 'sethlans-share/', 'PUT'), ('measurement retry', 'projects/<pk>/unreal-measurement/retry/', 'POST'),
]


@pytest.mark.parametrize('what, route, method', ADMIN_ONLY_ROUTES, ids=[row[0] for row in ADMIN_ONLY_ROUTES])
def test_what_stays_with_admins(what, route, method):
    """UR-DO-2: the route table lists no user, with or without the Unreal tick, for these routes (it is run as HTTP there)."""
    who = ROUTES[(route, method)]
    assert not ({'person', 'unreal_person'} & who) and 'admin' in who


def test_a_user_reads_the_supported_blender_versions(world):
    """UR-DO-2: the list a project form needs is open to a user (read only); ``available_series/`` stays admin-only."""
    listed = world.ann.get('/api/supported-versions/')
    assert listed.status_code == 200 and listed.json()
    assert world.ann.get(f"/api/supported-versions/{listed.json()[0]['id']}/").status_code == 200

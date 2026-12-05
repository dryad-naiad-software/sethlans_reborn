# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What an Unreal client token may do (Unreal plugin UP-MGR-3, -4, -5, -6).

A real Unreal token of the admin, sent as ``Authorization: Bearer``, through
the real viewsets: its six actions answer 2xx, everything else is 403 from
the gate, and a create is checked in the fixed order (kind selector 403,
then unknown keys 400). The Blender token's own scope is proved in
``test_client_token_scope.py``.
"""
from types import SimpleNamespace

import pytest

from workers.models import Asset, ClientKind, Project, SequenceDiscovery, SequenceSubmission
from workers.services import client_pairing

from .client_token_helpers import ANIMATIONS_URL, ASSETS_URL, JOBS_URL, PROJECTS_URL, bearer, paired_token
from .scene_helpers import scene_asset
from .sequence.sequence_helpers import MAP, PRESET, SEQUENCE
from .unreal_helpers import ARCHIVE_SHA, BUILD, SHARE, set_share, unreal_asset

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('fresh_client_limiters')]

SHARE_URL = '/api/sethlans-share/'
SUBMISSIONS = '/api/sequence-submissions/'
DISCOVERIES = '/api/sequence-discoveries/'
DENIED = "Not allowed for an Unreal connection."


@pytest.fixture
def world(admin_user, project, scene_roots, tmp_path, settings):
    """A Blender project, an Unreal asset, and the admin's Unreal Bearer client."""
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    set_share(SHARE)
    code, _ = client_pairing.create_code(admin_user, ClientKind.UNREAL)
    issued = client_pairing.redeem_code(
        code=client_pairing.normalize_code(code), client_kind=ClientKind.UNREAL,
        computer_name='Artist PC', client_version='1.0.0', host_version=BUILD,
    )
    blender_token, _ = paired_token(admin_user)
    world_ = SimpleNamespace(
        client=bearer(issued.token), blender=bearer(blender_token), project=project, unreal=unreal_asset(),
    )
    made = world_.client.post(SUBMISSIONS, _submission_body(world_), format='json')
    assert made.status_code == 201, made.data
    world_.submission = made.data['id']
    world_.blend_asset = scene_asset(project).pk
    return world_


def _asset_body(w, **extra):
    body = {'project': str(w.unreal.project.pk), 'name': 'FromUnreal', 'source_type': 'shared_project',
            'archive_path': 'incoming/new.zip', 'uproject_path': 'New/New.uproject', 'archive_sha256': ARCHIVE_SHA}
    body.update(extra)
    return body


def _submission_body(w, **extra):
    body = {'asset': w.unreal.pk, 'map': MAP, 'sequence': SEQUENCE, 'preset': PRESET}
    body.update(extra)
    return body


ALLOWED = {
    'share GET': lambda w: w.client.get(SHARE_URL),
    'project list': lambda w: w.client.get(PROJECTS_URL),
    'project create': lambda w: w.client.post(
        PROJECTS_URL, {'name': 'UnrealNew', 'renderer': 'UNREAL', 'engine_build': BUILD}, format='json'),
    'asset list': lambda w: w.client.get(ASSETS_URL),
    'asset create': lambda w: w.client.post(ASSETS_URL, _asset_body(w), format='multipart'),
    'submission create': lambda w: w.client.post(SUBMISSIONS, _submission_body(w), format='json'),
}


@pytest.mark.parametrize('call', list(ALLOWED.values()), ids=list(ALLOWED))
def test_the_six_allowed_actions_answer_2xx(world, call):
    """UP-MGR-3, -5, -6: ``CLIENT_KIND_ACTIONS['unreal']`` are the six actions an Unreal token may call."""
    resp = call(world)
    assert 200 <= resp.status_code < 300, resp.data


GATED = {
    'share PUT': lambda w: w.client.put(SHARE_URL, {'sethlans_share': ''}, format='json'),
    'share HEAD': lambda w: w.client.head(SHARE_URL),
    'share OPTIONS': lambda w: w.client.options(SHARE_URL),
    'project delete': lambda w: w.client.delete(f'{PROJECTS_URL}{w.unreal.project.pk}/'),
    'share PATCH': lambda w: w.client.patch(SHARE_URL, {'sethlans_share': ''}, format='json'),
    'submission list': lambda w: w.client.get(SUBMISSIONS),
    'submission retrieve': lambda w: w.client.get(f'{SUBMISSIONS}{w.submission}/'),
    'submission cancel': lambda w: w.client.post(f'{SUBMISSIONS}{w.submission}/cancel/', {}, format='json'),
    'discovery create': lambda w: w.client.post(DISCOVERIES, _submission_body(w), format='json'),
    'jobs list': lambda w: w.client.get(JOBS_URL),
    'animations list': lambda w: w.client.get(ANIMATIONS_URL),
}


@pytest.mark.parametrize('name', list(GATED))
def test_every_other_action_is_403_and_changes_nothing(world, name):
    """UP-MGR-3, -5, -6: the gate (or, off the scoped views, anonymous handling) refuses; nothing is made or lost."""
    counts = [m.objects.count() for m in (Project, Asset, SequenceSubmission, SequenceDiscovery)]
    resp = GATED[name](world)
    assert resp.status_code == 403, resp.data
    if name != 'discovery create':  # not a scoped view: answers as an anonymous caller
        assert resp.data == {'detail': DENIED}
    assert [m.objects.count() for m in (Project, Asset, SequenceSubmission, SequenceDiscovery)] == counts


CHECK_ORDER = {
    'project without renderer (BLENDER)': (lambda w: w.client.post(PROJECTS_URL, {'name': 'P'}, format='json'), 403),
    'project renderer BLENDER with unknown key': (lambda w: w.client.post(
        PROJECTS_URL, {'name': 'P', 'renderer': 'BLENDER', 'blender_version': 1}, format='json'), 403),
    'asset blend_file source type with unknown key': (lambda w: w.client.post(
        ASSETS_URL, _asset_body(w, source_type='blend_file', status='x'), format='multipart'), 403),
    'asset without source_type': (lambda w: w.client.post(
        ASSETS_URL, {'project': str(w.unreal.project.pk), 'name': 'A'}, format='multipart'), 403),
    'project unknown key': (lambda w: w.client.post(
        PROJECTS_URL, {'name': 'P', 'renderer': 'UNREAL', 'blender_version': 1}, format='json'),
        400, 'blender_version'),
    'asset unknown key': (lambda w: w.client.post(ASSETS_URL, _asset_body(w, status='x'), format='multipart'),
                          400, 'status'),
    'submission key only the admin may send': (lambda w: w.client.post(
        SUBMISSIONS, _submission_body(w, draft=None), format='json'), 400, 'draft'),
    'submission on a Blender asset': (lambda w: w.client.post(
        SUBMISSIONS, _submission_body(w, asset=w.blend_asset), format='json'), 400, None),
}


@pytest.mark.parametrize('name', list(CHECK_ORDER))
def test_kind_selector_comes_before_unknown_keys(world, name):
    """UP-MGR-4, -5: kind selector 403, then unknown keys 400, then validation 400; nothing is made."""
    call, status, *key = CHECK_ORDER[name]
    counts = [m.objects.count() for m in (Project, Asset, SequenceSubmission)]
    resp = call(world)
    assert resp.status_code == status, resp.data
    if status == 403:
        assert resp.data == {'detail': DENIED}
    elif key[0]:
        assert resp.data == {'detail': f'Unknown keys: {key[0]}.'}
    else:
        assert 'asset' in resp.data  # the serializer's validate_asset, not the key check
    assert [m.objects.count() for m in (Project, Asset, SequenceSubmission)] == counts


def test_lists_show_only_unreal_projects_and_shared_project_assets(world):
    """UP-MGR-3: project list is filtered to Unreal; asset list to Unreal projects and ``shared_project``."""
    projects = {p['name'] for p in world.client.get(PROJECTS_URL).data}
    assert projects == {world.unreal.project.name}
    assets = world.client.get(ASSETS_URL).data
    assets = assets['results'] if isinstance(assets, dict) else assets
    assert [a['id'] for a in assets] == [world.unreal.pk]


def test_a_blender_token_cannot_reach_the_unreal_actions(world):
    """UP-MGR-3, -5, -6: a Blender token is 403 on a submission create and the share ``GET``."""
    assert world.blender.post(SUBMISSIONS, _submission_body(world), format='json').status_code == 403
    assert world.blender.get(SHARE_URL).status_code == 403

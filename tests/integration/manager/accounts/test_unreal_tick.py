# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-DO-4 and UR-ED-1: Unreal work needs the tick an admin gives; reading, downloads, pause, cancel and delete do not."""
import pytest

from workers.models import Account, Job, Project, SequenceSubmission

from ..sequence.sequence_helpers import poll_ids
from ..unreal_helpers import BUILD
from .helpers import client_token_client

pytestmark = pytest.mark.django_db
URL = {
    'project': '/api/projects/{project}/', 'submission': '/api/sequence-submissions/{submission}/',
    'piece': '/api/jobs/{piece}/',
}
# (what, method, url, body, format): every call the tick guards, written for a version, its piece and its project.
REFUSED = [
    ('create an Unreal project', 'post', '/api/projects/', {'name': 'UProj', 'renderer': 'UNREAL', 'engine_build': BUILD},
     'json'),
    ('change an Unreal project', 'patch', '/api/projects/{project}/', {'name': 'Renamed'}, 'json'),
    ('create a shared-project asset', 'post', '/api/assets/',
     {'name': 'UAsset', 'project': '{project_uuid}', 'source_type': 'shared_project'}, 'multipart'),
    ('start a discovery', 'post', '/api/sequence-discoveries/', {}, 'json'),
    ('submit a sequence', 'post', '/api/sequence-submissions/', {}, 'json'),
    ('create an Unreal job', 'post', '/api/jobs/', {'name': 'J', 'asset_id': '{asset}'}, 'json'),
    ('requeue an Unreal job', 'post', '/api/jobs/{piece}/requeue/', None, 'json'),
    ('unpause an Unreal job', 'post', '/api/jobs/{piece}/unpause/', None, 'json'),
    ('unpause an Unreal project', 'post', '/api/projects/{project}/unpause/', None, 'json'),
    ('change the priority of an Unreal job', 'post', '/api/jobs/{piece}/priority/', {'priority': 0}, 'json'),
    ('change the priority of a version', 'post', '/api/sequence-submissions/{submission}/priority/', {'priority': 0},
     'json'),
    ('render a shot again', 'post', '/api/sequence-submissions/{submission}/shots/0/rerender/', None, 'json'),
    ('retry the sound', 'post', '/api/sequence-submissions/{submission}/retry-sound/', None, 'json'),
    ('retry the videos', 'post', '/api/sequence-submissions/{submission}/retry-video/', None, 'json'),
    ('merge the sound', 'post', '/api/sequence-submissions/{submission}/merge-sound/', None, 'json'),
    ('read the share', 'get', '/api/sethlans-share/', None, 'json'),
    ('download the plugin', 'get', '/api/unreal-plugin/5.8/windows/', None, 'json'),
    ('pair the plugin', 'post', '/api/client-pairing/', {'client_kind': 'unreal'}, 'json'),
]
KEPT = [
    ('read a version', 'get', '/api/sequence-submissions/{submission}/'),
    ('list versions', 'get', '/api/sequence-submissions/'),
    ('read a discovery list', 'get', '/api/sequence-discoveries/'),
    ('read an Unreal project', 'get', '/api/projects/{project}/'),
    ('download a version video', 'get', '/api/sequence-submissions/{submission}/download-video/'),
    ('pause an Unreal project', 'post', '/api/projects/{project}/pause/'),
    ('pause an Unreal job', 'post', '/api/jobs/{piece}/pause/'),
    ('cancel a version', 'post', '/api/sequence-submissions/{submission}/cancel/'),
    ('cancel an Unreal job', 'post', '/api/jobs/{piece}/cancel/'),
    ('delete a version', 'delete', '/api/sequence-submissions/{submission}/'),
    ('pair the Blender add-on', 'post', '/api/client-pairing/'),
    ('download the Blender add-on', 'get', '/api/blender-addon/'),
    ('list the plugin builds', 'get', '/api/unreal-plugin/'),
]


def _fill(value, scene):
    _world, submission, piece, _blender = scene
    names = {'project': submission.project_id, 'submission': submission.pk, 'piece': piece.pk, 'asset': submission.asset_id,
             'project_uuid': submission.project_id}
    if isinstance(value, dict):
        return {key: _fill(item, scene) for key, item in value.items()}
    if isinstance(value, str):
        return value.format(**names)
    return value


def _call(client, scene, method, url, body=None, kind='json'):
    args = {} if body is None else {'data': _fill(body, scene), 'format': kind}
    if body is None and method == 'post':
        args = {'data': {'client_kind': 'blender'} if url.endswith('client-pairing/') else {}, 'format': 'json'}
    return getattr(client, method)(_fill(url, scene), **args)


def _is_tick_refusal(response):
    return response.status_code == 403 and response.json().get('code') == 'unreal_not_allowed'


def _snapshot():
    return (list(Job.objects.order_by('pk').values()), list(Project.objects.order_by('pk').values('pk', 'name', 'is_paused')),
            list(SequenceSubmission.objects.order_by('pk').values('pk', 'priority', 'status')))


@pytest.mark.parametrize('what, method, url, body, kind', REFUSED, ids=[row[0] for row in REFUSED])
def test_a_user_without_the_tick_is_refused_unreal_work_and_nothing_changes(unreal_scene, what, method, url, body, kind):
    """UR-DO-4: 403 ``unreal_not_allowed`` for each Unreal action, with the plain sentence."""
    before = _snapshot()
    response = _call(unreal_scene[0].ann, unreal_scene, method, url, body, kind)
    assert _is_tick_refusal(response), (response.status_code, response.content)
    assert response.json()['detail'].endswith('Unreal work yet.')
    assert _snapshot() == before


@pytest.mark.parametrize('what, method, url, body, kind', REFUSED, ids=[row[0] for row in REFUSED])
def test_a_user_with_the_tick_is_not_refused_by_it(unreal_scene, what, method, url, body, kind):
    """UR-DO-4: with the tick the same calls get past the gate (other answers are the routes' own)."""
    world = unreal_scene[0]
    Account.objects.filter(user=world.users['ann']).update(may_send_unreal=True)
    response = _call(world.ann, unreal_scene, method, url, body, kind)
    assert not _is_tick_refusal(response), response.content
    assert response.status_code != 403, (what, response.content)


def test_an_admin_needs_no_tick(unreal_scene):
    """UR-DO-4: an admin may send Unreal work."""
    world = unreal_scene[0]
    response = _call(world.admin, unreal_scene, 'post', '/api/sequence-submissions/', {}, 'json')
    assert response.status_code == 400  # the body is checked; the gate is passed


@pytest.mark.parametrize('what, method, url', KEPT, ids=[row[0] for row in KEPT])
def test_reading_downloads_pause_cancel_delete_and_blender_pairing_stay_open(unreal_scene, what, method, url):
    """UR-DO-4: a user without the tick keeps reading, downloads, pause, cancel and delete of their own work."""
    response = _call(unreal_scene[0].ann, unreal_scene, method, url)
    assert not _is_tick_refusal(response), (what, response.content)
    assert response.status_code != 403 and response.status_code != 500, (what, response.status_code, response.content)


def test_a_user_with_the_tick_makes_unreal_jobs_only_through_submissions(unreal_scene):
    """UR-DO-4: the job route takes Blender work from a person; an Unreal asset there is 400 even with the tick."""
    world = unreal_scene[0]
    Account.objects.filter(user=world.users['ann']).update(may_send_unreal=True)
    response = _call(world.ann, unreal_scene, 'post', '/api/jobs/', {'name': 'J', 'asset_id': '{asset}'})
    assert response.status_code == 400 and 'asset_id' in response.json()


def test_an_unreal_client_token_follows_its_users_tick(unreal_scene):
    """UR-ED-3: the token acts as its user: the share is refused to a user without the tick, open with it."""
    world = unreal_scene[0]
    Account.objects.filter(user=world.users['ann']).update(may_send_unreal=True)
    token = client_token_client(world.users['ann'], 'unreal')
    assert token.get('/api/sethlans-share/').status_code == 200
    Account.objects.filter(user=world.users['ann']).update(may_send_unreal=False)
    assert _is_tick_refusal(token.get('/api/sethlans-share/'))


def test_a_withdrawn_tick_holds_the_queued_unreal_work_from_the_poll(unreal_scene, worker_with_token):
    """UR-DO-4: a poll does not offer queued Unreal jobs whose owner has no tick; ownerless and admin work stays."""
    world, submission, piece, _blender = unreal_scene
    client = worker_with_token[1]
    ann = world.users['ann']
    Account.objects.filter(user=ann).update(may_send_unreal=True)
    assert piece.pk in poll_ids(client)
    Account.objects.filter(user=ann).update(may_send_unreal=False)
    assert piece.pk not in poll_ids(client)
    Project.objects.filter(pk=submission.project_id).update(owner=None)
    assert piece.pk in poll_ids(client)
    Project.objects.filter(pk=submission.project_id).update(owner=world.boss)
    assert piece.pk in poll_ids(client)


def test_the_poll_needs_the_tick_and_an_approved_account_but_not_an_active_user(unreal_scene, worker_with_token):
    """UR-DO-4: the poll's SQL copy: no tick or a pending account holds the work; a deactivated owner's work stays offered."""
    world, submission, piece, _blender = unreal_scene
    client = worker_with_token[1]
    ann = world.users['ann']
    Account.objects.filter(user=ann).update(may_send_unreal=True)
    assert piece.pk in poll_ids(client)
    Account.objects.filter(user=ann).update(approval='pending')
    assert piece.pk not in poll_ids(client)
    Account.objects.filter(user=ann).update(approval='approved')
    type(ann).objects.filter(pk=ann.pk).update(is_active=False)
    assert piece.pk in poll_ids(client)
    Account.objects.filter(user=ann).update(may_send_unreal=False)
    assert piece.pk not in poll_ids(client)
    Project.objects.filter(pk=submission.project_id).update(owner=world.boss)
    type(ann).objects.filter(pk=world.boss.pk).update(is_active=False)
    assert piece.pk in poll_ids(client)

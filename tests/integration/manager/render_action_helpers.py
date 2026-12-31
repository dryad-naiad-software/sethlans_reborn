# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Not a test module.  Compares the ``actions`` of a render with what its routes really answer (#867)."""

from django.db import transaction

from workers.constants_project_cards import RenderAction

from .file_answers import close_file_answer

ROUTES = {'animation': '/api/animations/', 'tiled': '/api/tiled-jobs/', 'single': '/api/jobs/',
          'sequence': '/api/sequence-submissions/'}
_POSTS = {'pause': 'pause', 'resume': 'unpause', 'cancel': 'cancel', 'retry': 'requeue',
          'retry_assembly': 'retry-assembly'}


def listed(client, project_id, name=None):
    """The render called ``name``, or the first one, of the project's list."""
    results = client.get(f'/api/projects/{project_id}/renders/').data['results']
    return results[0] if name is None else next(row for row in results if row['name'] == name)


def _download(client, render, project_id, url):
    if render['kind'] in ('tiled', 'single'):
        pictures = client.get(f"/api/projects/{project_id}/renders/{render['kind']}/{render['id']}/pictures/").data
        if not pictures['pictures']:
            return False
        url = pictures['pictures'][0]['image']
    else:
        url += 'download-frames/' if render['kind'] == 'sequence' else 'download/'
    answer = client.get(url)
    close_file_answer(answer)
    return answer.status_code == 200


def _rerender(client, url):
    shots = client.get(url).data['shots']
    answers = [client.post(f"{url}shots/{shot['index']}/rerender/") for shot in shots]
    return any(answer.status_code == 200 and answer.data['requeued'] for answer in answers)


def _call(client, render, project_id, action):
    """Whether the route of ``action`` accepts the call and changes something."""
    url = f"{ROUTES[render['kind']]}{render['id']}/"
    if action == 'download':
        return _download(client, render, project_id, url)
    if action == 'delete':
        return client.delete(url).status_code == 204
    if action == 'priority':
        return client.post(f'{url}priority/', {'priority': 0}, format='json').status_code == 200
    if action == 'retry' and render['kind'] == 'sequence':
        return _rerender(client, url)
    answer = client.post(f'{url}{_POSTS[action]}/')
    if answer.status_code != 200:  # refused, or no such route for this kind
        return False
    counts = [value for key, value in answer.data.items() if key in ('paused', 'unpaused', 'requeued', 'retrying')]
    return render['kind'] == 'single' or not counts or bool(counts[0])


def routes_accept(client, render, project_id):
    """The actions whose route accepts them now; every call is undone."""
    accepted = []
    for action in RenderAction.values:
        with transaction.atomic():
            if _call(client, render, project_id, action):
                accepted.append(action)
            transaction.set_rollback(True)
    return accepted


def checked_actions(client, project_id, name=None):
    """The listed actions of a render, after comparing them with its routes."""
    render = listed(client, project_id, name)
    assert render['actions'] == routes_accept(client, render, project_id)
    return set(render['actions'])

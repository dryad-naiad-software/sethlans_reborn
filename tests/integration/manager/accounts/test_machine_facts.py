# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-OW-7: a person who is not an admin is told no machine's name, hostname or card, in any answer."""
import json

import pytest

from ..sequence.submission_helpers import shots_of
from .scope_helpers import CARD, HOSTNAME, NAME

pytestmark = pytest.mark.django_db
SECRETS = (NAME, HOSTNAME, CARD)
HIDDEN_JOB_FIELDS = ('assigned_worker', 'assigned_worker_hostname', 'assigned_worker_name', 'unreal_machines',
                     'unreal_machine_results', 'last_output')


def _urls(submission, piece, blender):
    project = submission.project_id
    return {
        'blender job': f'/api/jobs/{blender.pk}/', 'unreal piece': f'/api/jobs/{piece.pk}/', 'jobs': '/api/jobs/',
        'jobs of the project': f'/api/jobs/?asset__project={project}',
        'submission': f'/api/sequence-submissions/{submission.pk}/',
        'submissions': '/api/sequence-submissions/', 'project': f'/api/projects/{project}/', 'projects': '/api/projects/',
    }


def _answers(client, urls):
    answers = {}
    for label, url in urls.items():
        response = client.get(url)
        assert response.status_code == 200, (label, response.content)
        answers[label] = response.json()
    return answers


def test_no_answer_to_a_person_holds_a_machines_name_hostname_or_card(unreal_scene):
    """UR-OW-7: job, submission, shot and project answers with every machine fact set; the whole JSON is searched."""
    world, submission, piece, blender = unreal_scene
    for label, answer in _answers(world.ann, _urls(submission, piece, blender)).items():
        text = json.dumps(answer).lower()
        for secret in SECRETS:
            assert secret.lower() not in text, f'{label} names {secret}'


def test_the_same_answers_to_an_admin_do_name_them(unreal_scene):
    """UR-OW-7: the search above has teeth: an admin's answers hold the machine's facts."""
    world, submission, piece, blender = unreal_scene
    text = json.dumps(_answers(world.admin, _urls(submission, piece, blender))).lower()
    assert all(secret.lower() in text for secret in SECRETS)


def test_the_fields_that_hold_machine_facts_are_null_or_empty_for_a_person(unreal_scene):
    """UR-OW-7: the listed fields are null, ``failed_on`` is empty, ``unreal.card_kind`` is left out."""
    world, submission, piece, blender = unreal_scene
    answers = _answers(world.ann, _urls(submission, piece, blender))
    for label in ('blender job', 'unreal piece'):
        assert all(answers[label][field] is None for field in HIDDEN_JOB_FIELDS), label
        assert answers[label]['failed_on'] == []
    assert 'unreal.card_kind' not in answers['unreal piece']['render_settings']
    detail = answers['submission']
    assert detail['machines'] is None and all(shot['timings'] is None for shot in detail['shots'])
    assert detail['shots']
    assert answers['project']['unreal_measurement']['keys'] is None
    assert 'unreal_measurement' in answers['project']


def test_an_admin_keeps_every_machine_fact(unreal_scene):
    """UR-OW-7: the admin's job answer has the machine, its failures and the card kind."""
    world, submission, piece, blender = unreal_scene
    answers = _answers(world.admin, _urls(submission, piece, blender))
    job = answers['blender job']
    assert (job['assigned_worker_name'], job['assigned_worker_hostname'], job['failed_on']) == (NAME, HOSTNAME, [NAME])
    assert answers['unreal piece']['render_settings']['unreal.card_kind'] == '10de:2b85:00a1'
    assert answers['submission']['machines']
    assert [shot['timings'] for shot in answers['submission']['shots']][0]
    assert len(shots_of(submission)) == len(answers['submission']['shots'])


def test_a_blender_routing_note_names_no_machine_for_a_person(unreal_scene):
    """UR-OW-7: the note comes from the renderer strategy; the admin's names the machines, the person's does not."""
    world, _submission, _piece, blender = unreal_scene
    note = world.ann.get(f'/api/jobs/{blender.pk}/').json()['routing_note']
    assert note == 'Retry 1 of 2: waiting for another machine.'
    assert world.admin.get(f'/api/jobs/{blender.pk}/').json()['routing_note'].endswith(f'other than {NAME}.')

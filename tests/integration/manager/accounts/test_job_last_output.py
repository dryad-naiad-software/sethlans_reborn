# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The output of a failed render, for admins only, masked, and in no list (#889)."""
import pytest

from shared.render_output import OMITTED_HEAD_MARKER
from workers.models import Job, JobFailure, JobStatus

from .scope_helpers import NAME

pytestmark = pytest.mark.django_db
SECRET_LINE = 'Error: /home/ann/a.blend, token=abc123\n'
MASKED_LINE = 'Error: /home/[redacted]/a.blend, token=[redacted]\n'


def _url(job):
    return f'/api/jobs/{job.pk}/last-output/'


def _read(world, job, **fields):
    Job.objects.filter(pk=job.pk).update(**fields)
    response = world.admin.get(_url(job))
    assert response.status_code == 200, response.content
    return response


def test_an_admin_reads_it_masked_with_the_machine_and_the_try(unreal_scene):
    """#889: the text of a job that waits for its second try is the one of the first, on the machine that failed."""
    world, _submission, _piece, job = unreal_scene
    response = _read(world, job, last_output=OMITTED_HEAD_MARKER + SECRET_LINE)
    assert response.json() == {
        'renderer': 'BLENDER', 'machine': NAME, 'attempt': 1, 'cut': True, 'text': OMITTED_HEAD_MARKER + MASKED_LINE}
    assert response['Cache-Control'] == 'private, no-store'
    assert world.admin.get(f'/api/jobs/{job.pk}/').json()['last_output'] == OMITTED_HEAD_MARKER + MASKED_LINE


def test_which_try_a_text_belongs_to(unreal_scene, worker_with_token):
    """#889: a finished job adds one to its failures; a machine that only gave the job back made no try."""
    world, _submission, piece, job = unreal_scene
    done = _read(world, job, status=JobStatus.DONE, last_output='Saved').json()
    assert (done['machine'], done['attempt'], done['cut']) == (NAME, 2, False)
    JobFailure.objects.create(job=job, worker=worker_with_token[0], worker_name='Other', kind='refused')
    refused = _read(world, job, status=JobStatus.ERROR).json()
    assert (refused['machine'], refused['attempt']) == ('Other', None)
    assert _read(world, piece).json()['renderer'] == 'UNREAL'
    nothing = _read(world, job, last_output='').json()
    assert nothing == {'renderer': 'BLENDER', 'machine': None, 'attempt': None, 'cut': False, 'text': ''}


def test_nobody_else_reads_it(unreal_scene, worker_with_token):
    """#889: 404 for the job of somebody else, a coded refusal for one's own, 403 for a worker."""
    world, _submission, _piece, job = unreal_scene
    assert world.bob.get(_url(job)).status_code == 404
    own = world.ann.get(_url(job))
    assert (own.status_code, own.json()['code']) == (403, 'admin_only')
    assert worker_with_token[1].get(_url(job)).status_code == 403


def test_no_list_and_no_worker_answer_carries_it(unreal_scene, worker_with_token, django_assert_max_num_queries):
    """#889: up to 64 KB a job; the lists, the poll and the cancel check of a worker go without it, with no query each."""
    world, _submission, _piece, job = unreal_scene
    with django_assert_max_num_queries(60) as asked:
        rows = world.admin.get('/api/jobs/').json()
    rows = rows['results'] if isinstance(rows, dict) else rows
    assert rows and all('last_output' not in row for row in rows)
    assert not [query for query in asked.captured_queries if 'last_output' in query['sql']]
    worker, client = worker_with_token
    Job.objects.filter(pk=job.pk).update(status=JobStatus.RENDERING, assigned_worker=worker)
    job.refresh_from_db()
    held = {'HTTP_X_SETHLANS_CLAIM_GENERATION': str(job.claim_generation)}
    for answer in (client.get(f'/api/jobs/{job.pk}/'),
                   client.patch(f'/api/jobs/{job.pk}/', {'render_time_seconds': 3}, format='json', **held)):
        assert answer.status_code == 200 and 'last_output' not in answer.json(), answer.content


def test_a_failure_without_output_does_not_keep_the_text_of_an_earlier_try(unreal_scene, worker_with_token):
    """#889: a render thread that crashed sends only a reason; the old text would pass for its own."""
    world, _submission, _piece, job = unreal_scene
    worker, client = worker_with_token
    Job.objects.filter(pk=job.pk).update(status=JobStatus.RENDERING, assigned_worker=worker, last_output='old')
    job.refresh_from_db()
    answer = client.patch(f'/api/jobs/{job.pk}/', {'status': 'ERROR', 'error_message': 'crashed'}, format='json',
                          HTTP_X_SETHLANS_CLAIM_GENERATION=str(job.claim_generation))
    assert answer.status_code == 200, answer.content
    assert _read(world, job).json()['text'] == ''


def test_a_failed_shot_names_its_failed_piece(unreal_scene):
    """#889: "Show log" at a shot needs the job; a shot that did not fail names none."""
    world, submission, piece, _job = unreal_scene
    url = f'/api/sequence-submissions/{submission.pk}/'
    first = submission.shots.order_by('index').first()
    submission.shots.filter(pk=first.pk).update(status='ERROR')
    Job.objects.filter(pk=piece.pk).update(status=JobStatus.ERROR)
    shots = world.admin.get(url).json()['shots']
    assert [shot['failed_piece'] for shot in shots] == [piece.pk] + [None] * (len(shots) - 1)

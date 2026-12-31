# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Integration tests for an Unreal sequence as a project's current render (#859): shots, never single jobs."""

from datetime import timedelta

import pytest
from django.utils import timezone

from workers.models import Job, JobStatus, SequenceShot, SequenceSubmission

from .submission_helpers import finish_discovery, pieces_of, submit

pytestmark = pytest.mark.django_db


def _card(client, asset):
    return client.get(f'/api/projects/{asset.project_id}/').data


def _submission(submission, status, **fields):
    SequenceSubmission.objects.filter(pk=submission.pk).update(status=status, **fields)


def test_a_version_from_its_shots_to_its_end(admin_client, unreal, worker_with_token):
    """#859: one render, counted in shots; discovery, memory test, pieces and sound are no renders."""
    submission, _ = submit(admin_client, unreal)
    card = _card(admin_client, unreal)
    render = card['current_render']
    assert (render['kind'], render['id'], render['name']) == ('sequence', str(submission.pk), submission.name)
    assert (render['state'], render['total'], render['unit'], card['renders_total']) == ('waiting', 0, 'shots', 1)

    assert finish_discovery(*worker_with_token, submission.discovery).status_code == 200
    assert set(Job.objects.values_list('unreal_kind', flat=True)) == {'render', 'pilot', 'shots', 'audio'}
    card = _card(admin_client, unreal)
    assert (card['current_render']['state'], card['current_render']['total'], card['renders_total']) == ('waiting', 3, 1)

    # Every picture is finished and only the sound runs.
    pieces, sounds = (Job.objects.filter(sequence_submission=submission, unreal_kind=kind) for kind in ('render', 'audio'))
    pieces.update(status=JobStatus.DONE)
    sounds.update(status=JobStatus.RENDERING)
    SequenceShot.objects.filter(submission=submission).update(status='DONE')
    _submission(submission, 'RENDERING')
    assert _card(admin_client, unreal)['current_render']['state'] == 'assembling'

    SequenceShot.objects.filter(submission=submission, index=1).update(status='ERROR')
    sounds.update(status=JobStatus.DONE)
    _submission(submission, 'PARTLY_DONE', completed_at=submission.submitted_at)
    render = _card(admin_client, unreal)['current_render']
    assert (render['state'], render['done'], render['failed'], render['total']) == ('failed', 2, 1, 3)


def test_two_versions_and_their_pictures(admin_client, unreal, worker_with_token):
    """#861: the card shows its own version's newest preview, else the project's newest picture."""
    old, _ = submit(admin_client, unreal)
    assert finish_discovery(*worker_with_token, old.discovery).status_code == 200
    new, _ = submit(admin_client, unreal)
    now = timezone.now()

    def finish(submission, number, name, ago):
        piece = pieces_of(submission)[number]
        Job.objects.filter(pk=piece.pk).update(
            status=JobStatus.DONE, thumbnail=name, completed_at=now - timedelta(seconds=ago))

    def shown():
        render = _card(admin_client, unreal)['current_render']
        assert render['id'] == str(new.pk)
        return render['thumbnail'].rsplit('/', 1)[1]

    _submission(old, 'QUEUED', submitted_at=now - timedelta(hours=1))
    finish(old, 0, 'old.png', 1)
    assert shown() == 'old.png'
    finish(new, 0, 'new-first.png', 30)
    assert shown() == 'new-first.png'
    finish(new, 1, 'new-last.png', 20)
    assert shown() == 'new-last.png'

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the manager stores from a worker: names that fit the pictures, and masked texts."""
import io

import pytest
from PIL import Image

from workers.models import Job, Worker
from workers.services.worker_texts import for_persons

from .worker_write_race_helpers import JOBS_URL, create_claimed_job, png_upload

pytestmark = pytest.mark.django_db


@pytest.fixture
def job_id(settings, tmp_path, admin_client, worker_with_token, asset):
    settings.MEDIA_ROOT = str(tmp_path)
    return create_claimed_job(admin_client, *worker_with_token, asset, 'StoredNames')


def test_output_and_preview_are_named_after_their_formats(job_id, worker_with_token):
    """The stored name follows the picture's real format, for the output and for the preview."""
    preview = io.BytesIO()
    Image.new('RGB', (8, 8)).save(preview, format='JPEG')
    preview.seek(0)
    preview.name = 'preview.html'
    answer = worker_with_token[1].post(
        f'{JOBS_URL}{job_id}/upload_output/',
        data={'output_file': png_upload('frame_0001.html'), 'thumbnail': preview}, format='multipart')
    assert answer.status_code == 200, answer.data
    job = Job.objects.get(pk=job_id)
    assert job.output_file.name.endswith('/frame_0001.html.png')
    assert job.thumbnail.name.endswith('_thumbnail.jpg')


def test_a_failure_reason_is_masked_before_it_is_stored(job_id, worker_with_token):
    """Persons read it on the job: no machine name, no account name."""
    worker, client = worker_with_token
    type(worker).objects.filter(pk=worker.pk).update(hostname='DESKTOP-4F7K2')
    answer = client.patch(f'{JOBS_URL}{job_id}/', {
        'status': 'ERROR', 'error_message': r'DESKTOP-4F7K2: no such file C:\Users\ann\a.png'}, format='json')
    assert answer.status_code == 200, answer.data
    assert r'[redacted]: no such file C:\Users\[redacted]\a.png' in Job.objects.get(pk=job_id).error_message


def test_only_accepted_machines_lend_their_names():
    """A machine that waits for approval is not part of the farm yet; its name stays in the text."""
    Worker.objects.create(hostname='node-07', approval='accepted')
    Worker.objects.create(hostname='frame-01', approval='pending')
    assert for_persons('node-07: frame-01 failed') == ['[redacted]: frame-01 failed']

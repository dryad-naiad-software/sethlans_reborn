# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How long a JSON body the views read (#659): each path's own limit of
``body_limits``, not one number for all.  The servers in front refuse longer
bodies first (``test_waitress_body_limits.py``); this is Django's own check.
"""
import json

import pytest

from sethlans_manager.body_limits import RESULT_BODY_LIMIT, RESULT_PATHS, SMALL_BODY_LIMIT
from tests._sequence_bodies import shots_body

from .sequence.sequence_helpers import claimed_shots_job, post_shots
from .unreal_helpers import unreal_asset

pytestmark = pytest.mark.django_db


def _post_padded(client, path, size):
    """POST a JSON object of exactly *size* bytes."""
    return client.post(path, '{}'.ljust(size), content_type='application/json')


def test_a_shots_result_longer_than_the_small_limit_is_stored(admin_client, worker_with_token):
    """#659: a sequence of 2,000 shots; one limit for every path would refuse its result."""
    worker, client = worker_with_token
    discovery, job = claimed_shots_job(admin_client, unreal_asset(), worker, client)
    name = 'sh{:04d}_' + 'n' * 57
    body = shots_body(shots=[[name.format(i), i * 10, i * 10 + 10] for i in range(2000)], playback_range=[0, 20000])
    assert SMALL_BODY_LIMIT < len(json.dumps(body, separators=(',', ':'))) < RESULT_BODY_LIMIT

    response = post_shots(client, job.pk, body)

    assert (response.status_code, response.json()) == (200, {'status': 'DONE', 'discovery': discovery.pk, 'shots': 2000})


@pytest.mark.parametrize('path, limit', [(path.replace('*', '1'), RESULT_BODY_LIMIT) for path in RESULT_PATHS] + [
    ('/api/jobs/1/pilot-result/', SMALL_BODY_LIMIT),
])
def test_a_body_is_read_up_to_the_limit_of_its_path(worker_with_token, admin_client, path, limit):
    """#659: one byte more is a 413, the status the servers in front answer too."""
    client = admin_client if 'submissions' in path else worker_with_token[1]

    assert _post_padded(client, path, limit).status_code != 413
    response = _post_padded(client, path, limit + 1)

    assert (response.status_code, response.json()) == (413, {'detail': 'Request body too large.'})

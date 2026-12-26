# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: what the machine list says about a second memory test
with texture streaming on (#732): ``stale_reason`` while it is due,
``with_streaming`` while it runs and for a result that really streamed,
and ``streaming_reserve_mb`` when nothing but the reserve made it not fit.
The refusal text of a machine due a re-test blames no single cause.
"""

import pytest

from .machine_rows_helpers import key_args, keyed_job, machine, machines, row_of
from .machine_test_helpers import RETEST, pair_record
from .streaming_helpers import forced
from .unreal_pilot_helpers import claim, ready_worker

pytestmark = pytest.mark.django_db
DNF = {'verdict': 'does_not_fit', 'lower_bound_mb': 15300, 'gpu_total_mb': 16303, 'streaming_reserve_mb': 512}


@pytest.mark.parametrize('fields, is_forced, state, streaming, reserve', [
    ({'verdict': 'does_not_fit', 'stale': 'try_streaming'}, False, 'retest_due', False, 0),
    ({'pilot': 'RENDERING'}, True, 'testing', True, 0),
    ({'verdict': 'fits', 'texture_streaming': 'fully_load', 'streaming_reserve_mb': 512}, True, 'fits', True, 0),
    ({**DNF, 'texture_streaming': 'fully_load'}, True, 'does_not_fit', True, 512),
    ({**DNF, 'texture_streaming': 'off'}, True, 'does_not_fit', False, 0),
    ({'verdict': 'fits', 'texture_streaming': 'fully_load'}, False, 'fits', False, 0),
], ids=['due', 'running', 'fits', 'only-the-reserve', 'did-not-stream', 'the-preset-streams-itself'])
def test_the_row_of_a_second_test(admin_client, fields, is_forced, state, streaming, reserve):
    job = keyed_job()
    tested = machine('st-row')
    record = pair_record(*key_args(job), tested, **fields)
    if is_forced:
        forced(record)
    row = row_of(machines(admin_client, job), tested)
    assert (row['state'], row['with_streaming'], row['streaming_reserve_mb'], row['stale_reason']) == (
        state, streaming, reserve, fields.get('stale', ''))


def test_the_claim_refusal_blames_no_cause(worker_with_token):
    job = keyed_job()
    worker, client = ready_worker(worker_with_token[0]), worker_with_token[1]
    pair_record(*key_args(job), worker, verdict='does_not_fit', stale='try_streaming')
    resp = claim(client, job, worker)
    assert resp.status_code == 409 and RETEST in str(resp.data)

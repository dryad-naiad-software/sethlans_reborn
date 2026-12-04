# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Two redeems of one code at once (Blender add-on BA-MGR-4 step 5; chunk 1
integration test 2).

Two real request threads, each with its own connection, on a file SQLite
database in WAL mode as in production (``sqlite_file_db.py``; on other
vendors the test database itself). Both threads find the live code
before either marks it used: the lookup waits on a barrier, so the race
is forced every run instead of hoped for. Only the conditional update of
step 5 can then keep the second token from being made.
"""
import threading

import pytest
from django.db import connections
from rest_framework.test import APIClient

from workers.models import ClientKind, ClientPairingCode, ClientToken
from workers.services import client_pairing

from .client_token_helpers import REDEEM_URL, redeem_body
from .sqlite_file_db import sqlite_file_database  # noqa: F401 - fixture

pytestmark = pytest.mark.usefixtures('fresh_client_limiters')


def _run_together(*calls):
    """Run each call on its own thread; return their results (no thread dies silently)."""
    results, errors = [None] * len(calls), []

    def _target(index, call):
        try:
            results[index] = call()
        except Exception as exc:  # reported below
            errors.append(exc)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=_target, args=(i, c), daemon=True) for i, c in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not [t for t in threads if t.is_alive()], "a redeem thread is still running"
    assert not errors, errors
    return results


@pytest.mark.django_db(transaction=True)
def test_two_redeems_of_one_code_make_one_token(admin_user, sqlite_file_database, mocker):  # noqa: F811
    """BA-MGR-4 step 5: of two redeems at once exactly one wins; the other is 403, one token."""
    code, _ = client_pairing.create_code(admin_user, ClientKind.BLENDER)
    barrier = threading.Barrier(2)
    real_lookup = client_pairing._live_code_row

    def _lookup_then_wait(*args):
        row = real_lookup(*args)
        barrier.wait(timeout=10)  # both threads hold the live row before either writes
        return row

    mocker.patch.object(client_pairing, '_live_code_row', side_effect=_lookup_then_wait)

    def _redeem(name):
        def call():
            resp = APIClient().post(REDEEM_URL, redeem_body(code, computer_name=name), format='json')
            return resp.status_code, resp.data
        return call

    answers = _run_together(_redeem('PC one'), _redeem('PC two'))
    assert sorted(status for status, _ in answers) == [201, 403], answers
    assert [data for status, data in answers if status == 403] == [{'detail': 'Invalid or expired code.'}]
    assert ClientToken.objects.count() == 1
    assert ClientPairingCode.objects.get().used_at is not None

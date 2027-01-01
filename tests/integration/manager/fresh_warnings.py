# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fixtures that forget which rate-limited warnings were already logged.  Not a test module."""

import pytest


@pytest.fixture(autouse=True)
def _fresh_identity_warning_state(monkeypatch):
    """Give every test an empty shared-identity warning record.

    ``worker_reconcile`` rate-limits that warning per worker in module
    state; without this a test could inherit another test's record.
    """
    from workers.services import worker_reconcile
    monkeypatch.setattr(worker_reconcile, '_identity_warned_at', {})


@pytest.fixture(autouse=True)
def _fresh_cap_warnings():
    """Forget when the open-pilot cap was last logged.

    ``machine_tests`` logs the cap at most once an hour per worker pk in
    module state; pks repeat across tests, so without this a test could
    miss its WARNING because an earlier test logged it.
    """
    from workers.services.machine_tests import reset_cap_warnings
    reset_cap_warnings()
    yield
    reset_cap_warnings()

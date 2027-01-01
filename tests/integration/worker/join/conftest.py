# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fixtures of the worker-management join flows: the manager's own fixtures and the ``farm``."""
import pytest

from tests.integration.manager.conftest import (  # noqa: F401 - the manager side of the farm
    admin_user, default_version, reset_enroll_module_state, tls_manager,
)

# The farm fakes the cards and the capacity, so no benchmark row of its workers could be current: the manager's
# claim gate (BM-18) is opened as in the manager tests.
from tests._benchmark_gate_open import _open_benchmark_gate  # noqa: F401 - autouse
from tests._no_disk_alert import _no_disk_alert  # noqa: F401 - autouse, #932
from workers.services import worker_watch

from ._harness import Farm


@pytest.fixture
def farm(tls_manager, default_version, admin_user, mocker, monkeypatch, tmp_path, caplog):  # noqa: F811
    """A manager with an admin session, and the worker modules ready to act as nodes of it."""
    root = tmp_path / 'farm'
    root.mkdir()
    worker_watch.reset_for_tests()  # a test's injected watch start must not outlive it
    farm = Farm(tls_manager, root, monkeypatch, mocker, caplog)
    yield farm
    farm.teardown()
    worker_watch.reset_for_tests()

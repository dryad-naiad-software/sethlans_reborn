# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The ``world`` fixture of the ``--setup-apply`` tests."""
import pytest

from sethlans_worker_agent import config_store, unreal_switch
from sethlans_worker_agent.setup_cli import apply_cmd, cards_cmd, enroll
from sethlans_worker_agent.web_ui import auth, password_hash
from tests.unit.worker._card_choice import inv, xt_03, xt_23

from ._apply_world import ENROLL_PAIRS, FINGERPRINT, MANAGER_ID


@pytest.fixture
def world(monkeypatch, mocker):
    """The collaborators of ``apply_cmd.run``; returns the mocks a test inspects."""
    monkeypatch.delenv(unreal_switch.ENV_VAR, raising=False)
    monkeypatch.setattr(apply_cmd.socket, 'gethostname', lambda: 'render-node')
    monkeypatch.setattr(apply_cmd.time, 'sleep', lambda seconds: None)  # the token save's back-off never sleeps
    monkeypatch.setattr(cards_cmd, 'probe', lambda: inv(xt_03(), xt_23()))
    monkeypatch.setattr(password_hash, 'make', lambda password: 'HASH-OF-NEW')
    mocks = mocker.MagicMock()
    mocks.current_hash = mocker.patch.object(auth, 'current_hash', return_value='STORED-HASH')
    mocks.set_many = mocker.patch.object(config_store, 'set_many')
    mocks.clear_cache = mocker.patch.object(auth, 'clear_cache')
    mocks.enroll = mocker.patch.object(enroll, 'enroll_pairs', return_value=(
        {'api_token': 'token-from-the-manager', 'cert_fingerprint': FINGERPRINT, 'manager_id': MANAGER_ID},
        list(ENROLL_PAIRS)))
    return mocks

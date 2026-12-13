# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""WM-ID-5: ``--setup-apply`` answers the verify code of a pending enrollment (fixtures: ``conftest.py``)."""
import pytest

from sethlans_worker_agent.setup_cli import apply_cmd

from ._apply_world import ENROLL_PAIRS, FINGERPRINT, MANAGER_ID, _request


@pytest.mark.parametrize('status, shown', [('pending', True), ('accepted', False), (None, False)])
def test_the_verify_code_comes_with_a_pending_enrollment_only(world, mocker, status, shown):
    """WM-ID-5: a pending enrollment's answer carries the code of the token just saved; others do not."""
    result = {'api_token': 'token-from-the-manager', 'cert_fingerprint': FINGERPRINT, 'manager_id': MANAGER_ID}
    if status:
        result['status'] = status
    world.enroll.return_value = (result, list(ENROLL_PAIRS))
    mocker.patch.object(apply_cmd.verify_code, 'current_code', return_value='4F9XK2PB')

    answer = apply_cmd.run(_request())

    assert answer.get('verify_code') == ('4F9XK2PB' if shown else None) and ('verify_code' in answer) is shown

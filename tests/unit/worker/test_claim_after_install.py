# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#400: the poll offers only Blender versions the manager has heard of, and a refused claim logs
the manager's own reason.

The manager refuses a claim when the version is missing from the worker's last answered heartbeat
(``BlenderStrategy.claim_rejection``). The main loop passes (resend after an install, unanswered
heartbeats) are in ``tests/integration/worker/test_claim_after_install_loop.py``.
"""
import logging

import pytest

from sethlans_worker_agent import api_handler, job_processor, system_monitor
from sethlans_worker_agent.tool_manager import tool_manager_instance

OLD, VERSION = '4.2.1', '4.5.8'


@pytest.mark.parametrize('answered, advertised', [
    (frozenset(), None),
    (frozenset({OLD}), OLD),
], ids=['never-reported', 'one-of-two-reported'])
def test_the_poll_leaves_out_a_version_the_manager_never_heard_of(monkeypatch, mocker, answered, advertised):
    """#400: a version on disk but in no answered heartbeat is not advertised; with none advertised the
    parameter is left out, which the manager's poll filter reads as "no Blender jobs"."""
    mocker.patch.object(tool_manager_instance, 'scan_for_local_blenders',
                        return_value=[{'version': OLD}, {'version': VERSION}])
    monkeypatch.setattr(system_monitor, '_answered_blenders', answered)
    monkeypatch.setattr(system_monitor, '_versions_ready', True)  # a required version is installed (#776)

    params = job_processor._build_poll_params(['GPU'], {})

    assert params.get('available_versions') == advertised


class _Response:
    def __init__(self, status_code, body):
        self.status_code, self._body = status_code, body
        self.text = repr(body)

    def json(self):
        if isinstance(self._body, (dict, list)):
            return self._body
        raise ValueError("not JSON")


@pytest.mark.parametrize('body, reason', [
    ({'error': f"Worker does not have required Blender version {VERSION} installed."},
     f"Worker does not have required Blender version {VERSION} installed."),
    ({'error': "Job is not available for claiming."}, "Job is not available for claiming."),
    ('<html>Conflict</html>', "'<html>Conflict</html>'"),
], ids=['version-refusal', 'taken', 'not-json'])
def test_a_refused_claim_logs_the_managers_reason(mocker, caplog, body, reason):
    """#400: a 409 on a claim logs the manager's own reason (its JSON ``error``, else the body text),
    never the guess "claimed by another worker"."""
    mocker.patch.object(api_handler, '_retry_request', return_value=_Response(409, body))
    mocker.patch.object(api_handler, 'handle_auth_response', return_value=False)

    with caplog.at_level(logging.WARNING, logger=api_handler.__name__):
        assert api_handler.claim_job(7, 11, {'kind': 'cpu', 'card_keys': []}) is False

    messages = [r.getMessage() for r in caplog.records if r.name == api_handler.__name__]
    assert messages == [f"Manager refused the claim of job 7: {reason}"]

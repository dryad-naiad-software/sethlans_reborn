# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#895: the call that hands this machine's log to the manager."""
import logging
import threading
import types

import pytest
import requests

from sethlans_worker_agent import api_log
from sethlans_worker_agent.tls_adapter import PinUnavailableError

BODY = {'id': 'x', 'lines': [], 'cut': False}


class _Stop:
    """The shutdown event; ``set_after`` waits it is set."""

    def __init__(self, set_after=99):
        self.waits, self._set_after = [], set_after

    def wait(self, seconds):
        self.waits.append(seconds)
        return len(self.waits) >= self._set_after


@pytest.fixture
def session(mocker):
    fake = mocker.MagicMock()
    fake.__enter__.return_value = fake
    mocker.patch.object(api_log, 'pinned_session', return_value=fake)
    mocker.patch.object(api_log, 'get_auth_headers', return_value={'Authorization': 'Token t'})
    return fake


def _answers(session, *answers):
    session.request.side_effect = [
        types.SimpleNamespace(status_code=answer, close=lambda: None) if isinstance(answer, int) else answer
        for answer in answers]


@pytest.mark.parametrize('answers, outcome, detail', [
    ((204,), 'sent', ''),
    ((503, requests.exceptions.ConnectionError('manager.example'), 204), 'sent', ''),
    ((409,), 'refused', 'HTTP 409'),
    ((401,), 'refused', 'HTTP 401'),
    ((307,), 'refused', 'HTTP 307'),
    ((500, 500, 502), 'unsent', 'HTTP 502'),
    ((requests.exceptions.ReadTimeout('manager.example'),) * 3, 'unsent', 'ReadTimeout')],
    ids=['sent', 'sent-on-the-third', 'closed', 'token', 'redirect', 'server-error', 'no-answer'])
def test_the_answer_decides_the_outcome_without_a_line_in_the_log(session, caplog, answers, outcome, detail):
    """#895: only a 5xx and a network error are tried again; every line written here would be sent with the next log."""
    _answers(session, *answers)
    stop = _Stop()
    with caplog.at_level(logging.DEBUG):
        assert api_log.post_log(BODY, stop) == api_log.LogOutcome(outcome, detail)
    assert session.request.call_count == len(answers) and len(stop.waits) == len(answers) - 1
    assert caplog.records == [] and session.__exit__.called


def test_the_log_goes_only_to_the_managers_own_address(session):
    """#895: a redirect is not followed, else the log would go to an address whose certificate is not checked."""
    _answers(session, 204)
    api_log.post_log(BODY, threading.Event())
    call = session.request.call_args
    assert call.args[0] == 'post' and call.args[1].endswith('/heartbeat/log/')
    assert call.kwargs['json'] == BODY and call.kwargs['headers'] and call.kwargs['timeout']
    assert call.kwargs['allow_redirects'] is False and call.kwargs['stream'] is True


def test_the_stop_of_the_worker_ends_the_tries(session):
    """#895: no further try once the shutdown event is set."""
    _answers(session, 500, 500, 500)
    assert api_log.post_log(BODY, _Stop(set_after=1)).outcome == 'unsent'
    assert session.request.call_count == 1


def test_nothing_is_sent_when_the_managers_certificate_is_not_known(mocker):
    """#895: the log never goes over a connection whose certificate is not checked."""
    mocker.patch.object(api_log, 'pinned_session', side_effect=PinUnavailableError('unknown'))
    assert api_log.post_log(BODY, _Stop()) == api_log.LogOutcome('unsent', 'PinUnavailableError')

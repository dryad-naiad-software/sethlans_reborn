# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A worker page front end (Caddy) that fails for good while the worker waits to be enrolled (#698).

``agent.main`` runs through its setup phase with a fake supervisor and a fake
shutdown event on a fake clock, so nothing sleeps and no Caddy starts.
"""
import threading
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import agent, agent_caddy, agent_shutdown, config_store, enrollment_start, tls_setup
from sethlans_worker_agent import ui_password_env, worker_pause
from sethlans_worker_agent.config_store import get as read_store
from sethlans_worker_agent.setup_cli import enroll
from shared import polled_wait

REASON = "The worker's HTTPS front end (Caddy) stopped."


class World:
    """The clock, the shutdown event the worker waits on, and what happens at which second.

    A worker that notices nothing is asked to stop after ``GIVE_UP`` seconds, so a test fails instead of hanging.
    """
    GIVE_UP = 200.0

    def __init__(self):
        self.now = 0.0
        self.plan = []  # (second, action)
        self.waits = []
        self._stop = threading.Event()
        self.set, self.is_set = self._stop.set, self._stop.is_set
        self.error_event = threading.Event()  # the supervisor's

    def wait(self, timeout):
        self.waits.append(timeout)
        end = self.now + timeout
        for second, action in sorted(self.plan + [(self.GIVE_UP, self.set)], key=lambda item: item[0]):
            if self.now <= second <= end and not self.is_set():
                self.now = second
                action()
        if not self.is_set():
            self.now = end
        return self.is_set()


@pytest.fixture
def world(mocker, monkeypatch):
    """An unenrolled worker with no key, started up to its wait for enrollment."""
    w = World()
    monkeypatch.setattr(polled_wait, 'time', SimpleNamespace(monotonic=lambda: w.now))
    monkeypatch.setattr(agent, '_shutdown_event', w)
    monkeypatch.setattr(agent_shutdown, '_shutdown_event', w)
    monkeypatch.setattr(agent_shutdown, '_caddy_supervisor', None)
    monkeypatch.setattr(enrollment_start, '_key', None)
    monkeypatch.delenv(enrollment_start.ENV_NAME, raising=False)
    monkeypatch.setattr(agent.config, 'UI_ENABLED', True)
    for target, name in ((agent, 'configure_logging'), (ui_password_env, 'apply_or_exit'), (worker_pause, 'restore'),
                         (enrollment_start, 'take_key'), (agent.signal, 'signal'), (agent.stop_watch, 'start'),
                         (agent.launcher_watch, 'start'), (agent, 'start_server')):
        mocker.patch.object(target, name)
    mocker.patch('sethlans_worker_agent.idle_detection.session_win32.start_session_monitor')
    mocker.patch.object(agent.port_check, 'check_or_exit', return_value=True)
    mocker.patch.object(tls_setup, 'setup_certificates', return_value=('c', 'k', 'f'))
    w.supervisor = mocker.Mock(error_event=w.error_event)
    mocker.patch.object(agent_caddy, 'build_caddy_supervisor', return_value=w.supervisor)
    w.token = mocker.patch.object(config_store, 'get', return_value=None)
    mocker.patch.object(enrollment_start, '_saved_token_live', return_value=True)
    w.report = mocker.patch.object(agent.start_failure, 'report')
    w.stop_server = mocker.patch.object(agent_shutdown, 'stop_server')
    return w


def _save_token(world):
    return lambda: setattr(world.token, 'return_value', 'token')


@pytest.mark.parametrize('second', [0.0, 70.0], ids=['before-the-first-wait-ends', 'in-a-later-wait'])
def test_a_front_end_that_fails_during_the_wait_ends_the_worker(world, second):
    """#698: exit 1 with the main loop's reason after an orderly shutdown, within two seconds of the failure."""
    world.plan.append((second, world.error_event.set))

    with pytest.raises(SystemExit) as caught:
        agent.main([])

    assert caught.value.code == 1
    world.report.assert_called_once_with(REASON)
    world.supervisor.stop.assert_called_once_with()
    world.stop_server.assert_called_once_with()
    assert world.now - second <= 2.0


def test_a_token_saved_in_the_same_moment_is_left_in_place(world):
    """#698: the worker still ends with exit 1; the token stays saved, so the restarted worker is enrolled."""
    world.token.side_effect = read_store

    def fail_and_save():
        world.error_event.set()
        config_store.set_many([('manager.api_token', 'token')])
    world.plan.append((10.0, fail_and_save))

    with pytest.raises(SystemExit) as caught:
        agent.main([])

    assert caught.value.code == 1
    world.report.assert_called_once_with(REASON)
    assert read_store('manager.api_token') == 'token'


@pytest.mark.parametrize('caddy_ends_too', [False, True], ids=['quit', 'quit-that-ends-caddy'])
def test_a_shutdown_during_the_wait_is_no_failure(world, caddy_ends_too):
    """#698: a quit is seen at once and ends the worker normally, also when Caddy ends because of it."""
    def quit_worker():
        if caddy_ends_too:
            world.error_event.set()
        world.set()
    world.plan.append((70.1, quit_worker))

    assert agent.main([]) is None

    world.report.assert_not_called()
    world.supervisor.stop.assert_called_once_with()
    assert world.now == 70.1


def test_a_front_end_that_works_lets_the_enrollment_go_on(world):
    """#698: looking at the front end does not change the wait: a token saved meanwhile is found at the next look."""
    world.plan.append((70.0, _save_token(world)))

    assert agent._run_setup_phase() is True

    assert world.now == pytest.approx(120.0)  # a look every 60 s, as before
    world.report.assert_not_called()


def test_a_disabled_page_adds_no_exit_to_the_wait(world, monkeypatch):
    """#698: with the page disabled, its front end does not end the wait; the main loop looks later."""
    monkeypatch.setattr(agent.config, 'UI_ENABLED', False)
    world.error_event.set()
    world.plan.append((10.0, _save_token(world)))

    assert agent._run_setup_phase() is True

    assert world.waits == [60]
    world.report.assert_not_called()


def test_a_failed_front_end_never_cuts_an_enrollment_with_a_key(world, mocker, monkeypatch):
    """#698: the tries with a key need no page: an issued token is still saved, so the restarted worker is enrolled."""
    monkeypatch.setattr(enrollment_start, '_key', 'QX7M-4F9K-2PBR-N8TW')
    monkeypatch.setenv('SETHLANS_MANAGER_HOST', '192.0.2.5')
    monkeypatch.setenv('SETHLANS_MANAGER_PORT', '8443')
    world.error_event.set()
    enroll_pairs = mocker.patch.object(enroll, 'enroll_pairs', return_value=({'manager_id': 'id-1'}, []))
    save_token = _save_token(world)
    tries = iter([OSError(28, 'No space left on device'), None])

    def save(*_args, **_kwargs):
        error = next(tries)
        if error:
            raise error
        save_token()
    mocker.patch.object(config_store, 'set_many', side_effect=save)

    assert agent._run_setup_phase() is True

    enroll_pairs.assert_called_once()
    assert world.waits == [1]
    world.report.assert_not_called()

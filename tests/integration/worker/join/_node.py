# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One worker computer of the join farm (``_harness``): its saved settings folder and the real worker modules acting
as it (enrollment, registration, heartbeats, the main-loop pass, the render watcher's check, the worker page).

Module name starts with an underscore so pytest does not collect it.
"""
import json
import os
import sys
from io import BytesIO

import pytest
from urllib3.exceptions import InsecureRequestWarning

from sethlans_worker_agent import (
    api_auth, blender_stop, config, config_store, enrollment_start, hold, manager_state,
    system_monitor, worker_pause,
)
from sethlans_worker_agent.setup_cli import enroll as setup_enroll
from sethlans_worker_agent.web_ui import auth, wsgi_app

# The agent module does argparse at import time, which would consume pytest's argv.
_saved_argv = sys.argv
sys.argv = ['agent-test-runner']
try:
    from sethlans_worker_agent import agent as agent_module  # noqa: E402
finally:
    sys.argv = _saved_argv

PAGE_PASSWORD = 'join-page-pw-7d1c-Qx'


class _NoWait:
    """The shutdown event of the enrollment retries: never set, never waits."""

    @staticmethod
    def wait(_seconds=None):
        return False

    @staticmethod
    def is_set():
        return False


class _FakeRender:
    """A running Blender as ``check_manager`` sees it (it never exits on its own)."""

    pid = os.getpid()  # only read for its start time: the kill is replaced by a recorder

    @staticmethod
    def poll():
        return None


class Node:
    """One computer's worker: its own settings folder and its own share of the process-wide worker state."""

    def __init__(self, farm, label, hostname, number):
        self.farm, self.label, self.hostname, self.number = farm, label, hostname, number
        self.folder = farm.root / label
        self.folder.mkdir()
        self.state = farm.fresh_state()
        self.rendering = []  # job ids this node's stand-in renders were told to stop
        self.use()
        auth.set_password(PAGE_PASSWORD)

    def use(self):
        """Make this node the one the worker modules act as."""
        self.farm.switch(self)

    # --- what is saved ---------------------------------------------------------------------------
    def saved(self):
        """The node's ``config.json`` as it is on disk now (``{}`` before the first write)."""
        path = self.folder / 'config.json'
        return json.loads(path.read_text('utf-8')) if path.exists() else {}

    @property
    def uuid(self):
        return self.saved()['worker_uuid']

    @property
    def row(self):
        """The manager's list row of this worker."""
        return self.farm.admin.row(self)

    # --- enrollment and registration -------------------------------------------------------------
    def enroll_once(self, key=None):
        """One enrollment request through ``setup_cli.enroll``; returns ``(answer, pairs)``, raises on a refusal."""
        self.use()
        with pytest.warns(InsecureRequestWarning):
            return setup_enroll.enroll_pairs(self.farm.host, self.farm.port, key or self.farm.key, self.hostname)

    def enroll(self, key=None):
        """The worker's unattended enrollment with the key (``enrollment_start``); returns its exit code."""
        self.use()
        with pytest.warns(InsecureRequestWarning):
            code = enrollment_start._enroll_from_env(key or self.farm.key, _NoWait)
        if code == enrollment_start.ENROLLED:
            self.load_saved()
        else:
            self.farm.forget_logged_failure()
        return code

    def load_saved(self):
        """What ``enrollment_start`` does after enrolling: the saved token and address become live in ``config``."""
        manager = config_store.load().get('manager') or {}
        patch = self.farm.monkeypatch
        patch.setattr(config, 'API_TOKEN', manager.get('api_token') or '')
        patch.setattr(config, 'CERT_FINGERPRINT', manager.get('cert_fingerprint') or '')
        patch.setattr(config, 'MANAGER_ID', manager.get('manager_id') or '')
        patch.setattr(config, 'MANAGER_API_URL', setup_enroll.api_url(manager['host'], manager['port']))
        api_auth.clear_auth_failed()
        if manager_state.current() == manager_state.NOT_ENROLLED:
            manager_state.set_state(manager_state.UNKNOWN)

    def lose_token(self):
        """The saved token is gone (a lost or replaced settings file) while the machine id stays."""
        self.use()
        config_store.set_many([('manager.api_token', None)])
        self.farm.monkeypatch.setattr(config, 'API_TOKEN', '')

    def register(self):
        """The worker's registration heartbeat, as the loop's first step sends it; returns the worker id."""
        self.use()
        worker_id = system_monitor.register_with_manager(hold=hold.verdict())
        assert worker_id, 'the registration heartbeat was not answered'
        return worker_id

    def restart(self):
        """A restart of the worker program: its memory is gone, its saved settings are not.

        The program's start restores the saved pause before the first poll (``worker_pause.restore``).
        """
        self.use()
        self.farm.apply(self.farm.fresh_state(config.MANAGER_API_URL))
        self.load_saved()
        worker_pause.restore()

    # --- the worker loop -------------------------------------------------------------------------
    def beat(self):
        """One heartbeat as the loop sends it (the pass's real hold verdict); ``True`` when the manager answered."""
        self.use()
        system_monitor.send_heartbeat(hold=hold.verdict())
        return system_monitor._last_heartbeat_answered

    def loop_pass(self):
        """One real main-loop pass (heartbeat, then the polling gate, then poll and claim); the job ids claimed."""
        self.use()
        self.farm.claimed.clear()
        self.farm.clock.t += config.JOB_POLLING_INTERVAL_SECONDS  # the loop's wait ran out: the heartbeat is due
        agent_module._run_loop_iteration(worker_id=system_monitor.WORKER_ID)
        return list(self.farm.claimed)

    def check_render(self, job_id):
        """The render watcher's one check of the manager (``blender_stop.check_manager``); ``(answer, killed)``."""
        self.use()
        killed, job_data = [], {}
        self.farm.monkeypatch.setattr(blender_stop, 'terminate_process_tree', lambda pid, job: killed.append(job))
        answer = blender_stop.check_manager(job_id, _FakeRender, job_data)
        assert (job_data.get(blender_stop.STOPPED_KEY) is not None) == (answer == blender_stop.NOT_ASSIGNED)
        return answer, killed

    # --- the worker page -------------------------------------------------------------------------
    def page(self, method, path, body=None):
        """A request to the worker page's WSGI app with the page password; ``(status, JSON body)``."""
        self.use()
        raw = json.dumps(body).encode() if body is not None else b''
        environ = {'REQUEST_METHOD': method, 'PATH_INFO': path, 'REMOTE_ADDR': '127.0.0.1',
                   'HTTP_AUTHORIZATION': f'Bearer {PAGE_PASSWORD}', 'wsgi.input': BytesIO(raw),
                   'CONTENT_LENGTH': str(len(raw))}
        started = []
        body = wsgi_app.app(environ, lambda status, headers: started.append(status))
        return int(started[0].split()[0]), json.loads(b''.join(body))

    def status(self):
        """The ``worker`` part of the page's ``GET /api/status``."""
        code, body = self.page('GET', '/api/status')
        assert code == 200, body
        return body['worker']

    def control(self, action, body=None):
        """``POST /api/control/<action>``; ``(status, JSON body)``."""
        return self.page('POST', f'/api/control/{action}', body or {})

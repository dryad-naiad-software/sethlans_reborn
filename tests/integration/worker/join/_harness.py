# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One in-process farm for the worker-management flows (AC-1 to AC-8).

Real parts: the manager (every route, serializer, signal and the worker watch, served over TLS on loopback
by the ``tls_manager`` fixture) and the worker's own modules pointed at it: unattended enrollment
(``enrollment_start``, ``setup_cli.enroll``, ``enrollment_client``), the main-loop pass
(``agent._run_loop_iteration``: ``hold.verdict``, ``system_monitor.send_heartbeat``,
``agent._should_skip_polling``), ``api_auth`` with the token drop, ``api_handler`` over the certificate-pinned
session, ``blender_stop.check_manager``, ``worker_pause`` and the worker page's WSGI app (status and
control handlers).

Outside the parts, so faked: the machine's hardware report and installed Blender (one fixed version), the
Blender version sync (always ready), the process that would run Blender (a stand-in), the card and Unreal
parts of the heartbeat, the idle check and the loop's waits. ``main`` never runs Blender: a claim goes as far
as the manager's answer.

Several computers share this one process, so a :class:`Node` owns the process-wide worker state (the saved
settings folder, ``config`` token and address, the worker id, the manager's view, the pause) and swaps it in
whenever one of its methods runs. Every node's settings folder is below the test's ``tmp_path``; the farm
asserts that on every swap. Module name starts with an underscore so pytest does not collect it.
"""
import types
from pathlib import Path
from urllib.parse import urlsplit

from django.core.files.base import ContentFile

from sethlans_worker_agent import (
    api_auth, api_handler, config, config_store, enrollment_start, hold, job_processor, manager_state,
    poll_wake, system_monitor, tls_adapter, version_sync, worker_pause,
)
from sethlans_worker_agent.identity import heartbeat as identity_heartbeat
from sethlans_worker_agent.tool_manager import tool_manager_instance
from sethlans_worker_agent.web_ui import status as web_status
from workers.models import Asset, Job, Project, SupportedBlenderVersion

from tests.integration.manager.conftest import TEST_ENROLLMENT_KEY_CANONICAL

from ._admin import Admin
from ._node import Node

REAL_VERDICT = hold.verdict  # taken at import: the worker integration conftest replaces it in each test
BLENDER = '4.2.19'
_ADMIN = ('admin', 'testpass123')  # the ``admin_user`` fixture
_CONFIG_NAMES = ('API_TOKEN', 'CERT_FINGERPRINT', 'MANAGER_ID', 'MANAGER_API_URL')
_MONITOR_NAMES = ('WORKER_ID', '_versions_ready', '_answered_blenders', '_last_heartbeat_answered')


def _forget_tls_state():
    """Close this thread's session and forget the process pin (as the unit suite does before each test)."""
    session = getattr(tls_adapter._thread_local, 'session', None)
    if session is not None:
        session.close()
        del tls_adapter._thread_local.session
    tls_adapter._thread_local.pinned = False
    tls_adapter.clear_pin()


class Farm:
    """One manager, an admin session and any number of worker nodes in this process."""

    def __init__(self, manager, root, monkeypatch, mocker, caplog):
        self.manager, self.root, self.monkeypatch, self.mocker = manager, Path(root), monkeypatch, mocker
        self.caplog = caplog
        parts = urlsplit(manager.base_url)
        self.host, self.port = parts.hostname, parts.port
        self.key = TEST_ENROLLMENT_KEY_CANONICAL
        self.current = None
        self.claimed = []
        self.nodes = []
        self.version, _ = SupportedBlenderVersion.objects.get_or_create(
            series='4.2', defaults={'resolved_version': BLENDER, 'is_default': True})
        self.admin = Admin(*_ADMIN)
        self._isolate()
        self._fake_the_outside()

    # --- isolation ------------------------------------------------------------------------------
    def _isolate(self):
        """Nothing resolves to the real profile: every worker folder is below the test's temporary folder."""
        _forget_tls_state()
        self.monkeypatch.setenv('SETHLANS_WORKER_DATA_DIR', str(self.root / 'unused'))
        self.monkeypatch.setenv('SETHLANS_MANAGER_HOST', self.host)
        self.monkeypatch.setenv('SETHLANS_MANAGER_PORT', str(self.port))
        self.monkeypatch.delenv('SETHLANS_WORKER_NAME', raising=False)
        self.monkeypatch.setattr(enrollment_start, 'socket',
                                 types.SimpleNamespace(gethostname=lambda: self.current.hostname))
        self._assert_isolated()

    def _assert_isolated(self):
        resolved = config_store.user_config_path().resolve()
        assert resolved.is_relative_to(self.root.resolve()), f'worker config would be written to {resolved}'

    def _fake_the_outside(self):
        """The parts of a real worker that lie outside the join (see the module docstring)."""
        patch, mocker = self.monkeypatch, self.mocker
        patch.setattr(system_monitor, 'get_system_info', self._system_info)
        for name in ('_get_ui_url', '_add_unreal_payload', '_add_active_job_ids'):
            patch.setattr(system_monitor, name, lambda *args: None)
        patch.setattr(system_monitor, '_get_ui_cert_fingerprint', lambda: '')
        mocker.patch.object(system_monitor.card_payload, 'add_to')
        mocker.patch.object(system_monitor.card_choice, 'apply_manager_dismissals')
        mocker.patch.object(system_monitor.card_remote, 'handle_response')
        mocker.patch('sethlans_worker_agent.config.get_schedule_config', return_value={})
        mocker.patch.object(tool_manager_instance, 'scan_for_local_blenders',
                            return_value=[{'version': BLENDER, 'platform': 'windows-x64'}])
        mocker.patch.object(version_sync, 'sync_versions', return_value=True)
        mocker.patch('sethlans_worker_agent.idle_detection.is_idle', return_value=True)  # the real hold verdict runs
        patch.setattr(hold, 'verdict', REAL_VERDICT)
        mocker.patch.object(version_sync, 'process_pending_downloads')
        mocker.patch.object(version_sync, 'process_pending_removals')
        mocker.patch.object(job_processor, 'get_active_jobs_snapshot', return_value={})
        mocker.patch.object(job_processor, 'maybe_assert_gpu_list_unchanged')
        mocker.patch.object(job_processor, 'capacity_is_full', return_value=False)
        mocker.patch('sethlans_worker_agent.poll_wake.wait')
        self.clock = types.SimpleNamespace(t=1000.0)  # poll_wake's clock: each loop pass starts a polling interval later
        patch.setattr(poll_wake, '_clock', lambda: self.clock.t)
        patch.setattr(job_processor, 'get_and_claim_job', self._poll_and_claim)
        mocker.patch.object(web_status, 'get_gpu_device_details', return_value=[])
        mocker.patch.object(web_status, 'get_cpu_thread_count', return_value=8)
        mocker.patch.object(web_status, 'current_ip_address', return_value='127.0.0.1')

    def _system_info(self):
        node = self.current
        return {'hostname': node.hostname, 'ip_address': f'10.0.0.{node.number}', 'os': 'Linux',
                'cpu_name': 'Test CPU', 'available_tools': {'blender': [BLENDER]}}

    def _poll_and_claim(self, worker_id):
        """What the loop's claim step does against the manager, without a render thread: poll, claim the first."""
        jobs = api_handler.poll_for_available_jobs(job_processor._build_poll_params(['CPU', 'GPU', 'ANY'], {}))
        if jobs and api_handler.claim_job(jobs[0]['id'], worker_id):
            self.claimed.append(jobs[0]['id'])
        return None

    # --- the process-wide worker state, per node -------------------------------------------------
    def fresh_state(self, api_url=None):
        """The state of a worker program that has just started (nothing loaded, nothing known)."""
        return {'API_TOKEN': '', 'CERT_FINGERPRINT': '', 'MANAGER_ID': '', 'WORKER_ID': None,
                'MANAGER_API_URL': api_url or self.manager.base_url, '_versions_ready': False,
                '_answered_blenders': frozenset(), '_last_heartbeat_answered': False,
                'manager_state': manager_state.UNKNOWN, 'last_result': None, 'paused': False,
                'auth_failed': (False, None)}

    @staticmethod
    def _capture():
        state = {name: getattr(config, name) for name in _CONFIG_NAMES}
        state.update({name: getattr(system_monitor, name) for name in _MONITOR_NAMES})
        state.update(manager_state=manager_state.current(), last_result=identity_heartbeat._last_result,
                     paused=worker_pause.is_paused(),
                     auth_failed=(api_auth._auth_failed.is_set(), api_auth._refused_token))
        return state

    def apply(self, state):
        patch = self.monkeypatch
        for name in _CONFIG_NAMES:
            patch.setattr(config, name, state[name])
        for name in _MONITOR_NAMES:
            patch.setattr(system_monitor, name, state[name])
        patch.setattr(manager_state, '_state', state['manager_state'])
        patch.setattr(identity_heartbeat, '_last_result', state['last_result'])
        (worker_pause._event.set if state['paused'] else worker_pause._event.clear)()
        failed, refused = state['auth_failed']
        patch.setattr(api_auth, '_refused_token', refused)
        (api_auth._auth_failed.set if failed else api_auth._auth_failed.clear)()

    def switch(self, node):
        """Act as ``node`` from now on: park the current node's state, load this node's folder and state."""
        if self.current is node:
            return
        if self.current is not None:
            self.current.state = self._capture()
        self.current = node
        self.monkeypatch.setenv('SETHLANS_WORKER_DATA_DIR', str(node.folder))
        self._assert_isolated()
        tls_adapter.clear_pin()
        self.apply(node.state)
        poll_wake.reset_for_tests()  # one process, several nodes: each starts with its own heartbeat timing

    # --- the farm ---------------------------------------------------------------------------------
    def node(self, label, hostname):
        node = Node(self, label, hostname, len(self.nodes) + 1)
        self.nodes.append(node)
        return node

    def enrolled_node(self, label, hostname, accept=True):
        """A node that enrolled, registered and (unless ``accept`` is false) was accepted by the admin."""
        node = self.node(label, hostname)
        assert node.enroll() == enrollment_start.ENROLLED
        node.register()
        if accept:
            self.admin.accept(node)
            assert node.beat()
        return node

    def queue_job(self):
        """A QUEUED Blender job on the farm's Blender version."""
        number = Job.objects.count() + 1
        project = Project.objects.create(name=f'JoinProject{number}', blender_version=self.version)
        asset = Asset(project=project, name=f'JoinAsset{number}',
                      blend_file=ContentFile(b'BLENDER' + b'\x00' * 57, name='join.blend'))
        asset.save()
        return Job.objects.create(name=f'JoinJob{number}', asset=asset, output_file_pattern='//render/#.png')

    def forget_logged_failure(self):
        """Drop the log records of a refused enrollment, and with them the connection their exception holds.

        The log capture keeps each record of the running phase, and a record's exception holds its
        traceback, whose frames hold the enrollment's connection. Left open, the manager's stop waits
        out the connection's timeout (10 s).
        """
        self.caplog.clear()

    def teardown(self):
        _forget_tls_state()

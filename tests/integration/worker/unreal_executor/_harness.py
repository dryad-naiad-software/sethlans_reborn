# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Harness for the executor integration tests: a real cache under ``tmp_path``,
a local directory standing in for the share, the fake engine, a fake GPU
sampler and a fake manager (cancel watcher, release, upload, pilot-result,
shots-result, frames, piece-result, sound-result). ``sampler = None`` runs a job with no GPU memory reading at all.
The known-folder check gets a made-up answer (``passing_folder_check``), so these tests do not depend on this
computer's shell-folder settings (#956).
"""
import functools
import json
import random
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import psutil

from sethlans_worker_agent import api_extras
from sethlans_worker_agent.executors.base import ExecutionContext
from sethlans_worker_agent.project_archive import workspace
from sethlans_worker_agent.unreal_executor import (
    adapter_choice, detection, executor, isolation_state, job_params, reserve, startup_recovery, user_state,
    vram_gate_check)
from sethlans_worker_agent.unreal_executor.delivery import DeliveryDeps
from sethlans_worker_agent.unreal_executor.vram import GpuMem, GpuMemoryReading
from shared.port_probe import port_is_free
from tests.integration.worker.project_archive._helpers import (
    SHARE_ROOT, AlwaysReachable, limits, local_resolver, make_cache, make_zip)
from tests.integration.worker.unreal_executor._fake_ue import FAKE_UE_SCRIPT, make_fake_engine

BUILD = '5.8.4-58902052'
GPU = 'NVIDIA GeForce RTX 5090'
CARD_KEY = 'pci:0000:01:00.0'
KIND = '10de:2b85:00a1'  # the card kind of the fake card: choose_adapter's ids
ADAPTER_INDEX = 1  # not 0, so a launch that ignored the choice would show
OVERRIDES = {'Constraints.NewEvaluation': '1', 'r.Streaming.PoolSize': '9000'}


# Below the dynamic ranges of Windows (49152 and up) and Linux (32768 and up): the system never
# hands these to another program's outgoing connection.
PORT_RANGE = range(20000, 32000)
SLOT_PORTS = 2  # slot n uses the harness's port + n; no test here runs more than two slots


def free_port(count: int = SLOT_PORTS, start=None) -> int:
    """The first of ``count`` consecutive free ports in ``PORT_RANGE`` (#622).

    The search starts at ``start``, else at a random place, so two test processes rarely pick the same ports.
    """
    blocks = len(PORT_RANGE) // count
    first = random.SystemRandom().randrange(blocks) if start is None else (start - PORT_RANGE.start) // count
    for step in range(blocks):
        port = PORT_RANGE.start + (first + step) % blocks * count
        # The any-address: the worker's port check counts a listener on any address.
        if all(port_is_free('0.0.0.0', p) for p in range(port, port + count)):
            return port
    raise RuntimeError(f'No {count} consecutive free ports in {PORT_RANGE.start}-{PORT_RANGE.stop - 1}')


def passing_folder_check(profile, clock):
    """Stands for ``isolation_state._check``: the real comparison over a made-up probe answer for ``profile``."""
    answer = json.dumps({'folders': user_state.expected_known_folders(profile)})
    return user_state.evaluate_probe_output(answer, profile, clock)


class FakeSampler:
    """Card readings: 1,000 MB used while no fake UE runs, 3,000 MB while one does."""

    def __init__(self, exe: Path):
        self.exe = str(exe).lower()

    def _busy(self) -> bool:
        for proc in psutil.process_iter(['exe']):
            if (proc.info.get('exe') or '').lower() == self.exe:
                return True
        return False

    def reading(self):
        used = 3000 if self._busy() else 1000
        gpu = GpuMem(0, GPU, 32607, used, None, None, CARD_KEY, card_kind=KIND)
        return GpuMemoryReading(time.monotonic(), 'nvidia-smi', (gpu,), measures_card=True)

    def fresh(self, max_age_s, deadline):
        return self.reading()

    def latest(self):
        return self.reading()


@dataclass
class FakeManager:
    releases: list = field(default_factory=list)
    uploads: list = field(default_factory=list)
    pilot_bodies: list = field(default_factory=list)
    shots_bodies: list = field(default_factory=list)
    frames: list = field(default_factory=list)
    piece_bodies: list = field(default_factory=list)
    sounds: list = field(default_factory=list)
    memory_reports: list = field(default_factory=list)  # (job_id, body) of memory-report/ (FR-MT-S-4)
    status: str = 'RENDERING'
    pilot_report: object = None
    shots_report: object = None
    frame_sink: object = None
    piece_sink: object = None
    sound_sink: object = None

    def deps(self) -> DeliveryDeps:
        return DeliveryDeps(release_job=lambda job_id, reason: self.releases.append((job_id, reason)) or True,
                            mark_unreachable=lambda reason: None, upload=self.upload, report_pilot=self.report,
                            report_shots=self.report_shots, upload_frame=self.upload_frame,
                            report_piece=self.report_piece, upload_sound=self.upload_sound,
                            report_memory=self.report_memory)

    def report_memory(self, job_id, body, attempts=api_extras.PILOT_ATTEMPTS):
        self.memory_reports.append((job_id, body))
        return api_extras.PilotReport('done', 200)

    def upload_sound(self, job_id, handle, offset, skipped, render_s, summary, cause=None):
        """``sound-result/`` (FR-SA-6); ``sound_sink`` (a callable) replaces it, e.g. the real endpoint."""
        if self.sound_sink is not None:
            return self.sound_sink(job_id, handle, offset, skipped, render_s, summary)
        self.sounds.append((job_id, handle.read(), offset, skipped))
        return api_extras.PilotReport('done', 200)

    def report_shots(self, job_id, body):
        self.shots_bodies.append((job_id, body))
        return self.shots_report or api_extras.PilotReport('done', 200)

    def upload_frame(self, job_id, frame, handle, filename):
        """``frames/`` (FR-SW-10); ``frame_sink`` (a callable) replaces it, e.g. the real endpoint."""
        if self.frame_sink is not None:
            return self.frame_sink(job_id, frame, handle, filename)
        self.frames.append((job_id, frame, filename, handle.read()))
        return api_extras.PilotReport('done', 200)

    def report_piece(self, job_id, body):
        self.piece_bodies.append((job_id, body))
        return self.piece_sink(job_id, body) if self.piece_sink is not None else api_extras.PilotReport('done', 200)

    def upload(self, job_id, handle, filename):
        self.uploads.append((job_id, filename, handle.read()))
        return True

    def report(self, job_id, body):
        self.pilot_bodies.append(body)
        return self.pilot_report or api_extras.PilotReport('done', 200)


class Harness:

    def __init__(self, tmp_path: Path, monkeypatch, opts=None):
        self.tmp = Path(tmp_path)
        self.cache = make_cache(self.tmp)
        startup_recovery.mark_ready_for_tests(self.cache)
        engine = self.tmp / 'UE_5.8'
        self.exe = self.make_engine(engine)
        self.install = detection.EngineInstall(root=engine, editor_cmd=self.exe, build=BUILD, supported=True,
                                               reason='', source='config')
        self.share = self.tmp / 'share'
        (self.share / 'incoming').mkdir(parents=True)
        self.sha = make_zip(self.share / 'incoming' / 'demo.zip', self.project_files(opts or {}))
        self.port = free_port()
        monkeypatch.setattr(executor.config_unreal, 'ZEN_PORT', self.port)
        monkeypatch.setattr(isolation_state, '_check', passing_folder_check)
        self.make_profile()
        self.sampler = FakeSampler(self.exe)
        self.manager = FakeManager()
        self.choices = []

    def make_engine(self, root) -> Path:
        return make_fake_engine(root)

    def project_files(self, opts) -> dict:
        return {'Demo/Demo.uproject': FAKE_UE_SCRIPT.encode('utf-8'),
                'Demo/fake_ue.json': json.dumps(opts).encode('utf-8'),
                'Demo/Config/DefaultEngine.ini': b'[/Script/Engine.RendererSettings]\nr.X=1\n'}

    def make_profile(self) -> None:
        profile = user_state.profile_dir(self.cache.layout.root)
        user_state.ensure_profile(profile)
        assert isolation_state.register(profile).ok

    kind = KIND  # the card kind of this machine's results and of a pilot

    def job(self, job_id, kind='render', frame=1000, peak=2000):
        """A render or audio job carries one machine result of ``self.kind``; a pilot that card kind."""
        results = [{'measurement_id': 1, 'card_kind': self.kind, 'peak_mb': peak, 'ram': None,
                    'shared_peak_mb': None, 'driver_version': None,
                    'streaming_forced': False}] if kind in ('render', 'audio') else None
        settings = {'unreal.map': '/Game/Maps/Main', 'unreal.sequence': '/Game/Seq/Edit',
                    'unreal.preset': '/Game/Presets/MRG', 'unreal.output_format': 'PNG'}
        if kind == 'pilot':
            settings['unreal.card_kind'] = self.kind
        return {'id': job_id, 'renderer': 'UNREAL', 'unreal_kind': kind,
                'unreal_machine_results': results, 'engine_build': BUILD,
                'start_frame': frame, 'end_frame': frame, 'render_settings': settings,
                'asset': {'id': 12, 'source_type': 'shared_project', 'archive_path': 'incoming/demo.zip',
                          'uproject_path': 'Demo/Demo.uproject', 'archive_sha256': self.sha,
                          'project_details': {'unreal_cvar_overrides': dict(OVERRIDES)}}}

    def piece(self, job_id, start=100, end=129, lead=30, fmt='PNG', settings=None, submission=7, **extra):
        """A sequence piece (FR-SW-1): kept frames ``start..end`` after ``lead`` lead-in frames, one shot by default."""
        data = self.job(job_id, frame=start)
        data.update(end_frame=end, unreal_lead_in_frames=lead, sequence_submission=submission)
        data['render_settings'].update(settings or {'unreal.output_format': fmt, 'unreal.shot_set_sha256': 'c' * 64,
                                                    'unreal.piece_shots': [[1, start, end + 1]]})
        data['render_settings'].update(extra)
        return data

    def audio(self, job_id, start=0, end=299, lead=0, shots=None, submission=7):
        """An audio job (FR-SA-1): the run ``start..end`` after ``lead`` frames, its shot parts (100 frames each)."""
        data = self.job(job_id, kind='audio', frame=start)
        data.update(end_frame=end, unreal_lead_in_frames=lead, sequence_submission=submission)
        del data['render_settings']['unreal.output_format']
        data['render_settings']['unreal.piece_shots'] = shots or [
            [i + 1, s, min(s + 100, end + 1)] for i, s in enumerate(range(start, end + 1, 100))]
        return data

    def run_deps(self):
        deps = executor.default_run_deps()
        deps.cache = lambda: self.cache
        deps.limits = limits
        deps.reachability = AlwaysReachable
        deps.prepare_workspace = functools.partial(workspace.prepare_workspace, resolve=local_resolver(self.share),
                                                   share_validator=lambda path: str(path))
        deps.sampler = lambda: self.sampler
        deps.delivery = self.manager.deps()
        deps.get_assignment = lambda job_id: (self.manager.status, 1)
        deps.worker_id = lambda: 1
        deps.prep_timeout_s = lambda: 300
        deps.choose_adapter = self.choose_adapter  # no real DXGI probe or saved card choice in these tests
        return deps

    def choose_adapter(self, job_id, key=None, claim_id=None):
        self.choices.append((job_id, key))
        return adapter_choice.Choice(job_id, CARD_KEY, GPU, ADAPTER_INDEX, 0x10DE, 0x2B85, 0xA1)

    def reservation(self, job_data):
        params = job_params.validate_job_data(job_data).with_share_root(SHARE_ROOT)
        gate = vram_gate_check.evaluate(params, self.sampler.reading() if self.sampler is not None else None)
        assert gate.ok, gate.message
        return reserve.UnrealReservation(params, self.install, gate, on_release=lambda: None)

    def execute(self, job_data, shutdown=None):
        job_data['_renderer_reservation'] = self.reservation(job_data)
        ex = executor.UnrealExecutor(reserve_deps=executor.default_reserve_deps(), run_deps=self.run_deps())
        ctx = ExecutionContext(None, None, None, shutdown or threading.Event())
        result = ex.execute(job_data, ctx)
        if result.after_report is not None:
            result.after_report()
        return result


def summary(result) -> dict:
    out = {}
    for line in result.stdout.splitlines():
        key, _, value = line.split(' ', 1)[1].partition('=')
        out.setdefault(key, value)
    return out

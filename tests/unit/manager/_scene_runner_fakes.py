# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Fakes for the scene reader's child runner tests (Blender scenes SC-RD-2,
test 6): a scene reply, a child process, a clock and the ``runner.Hooks``
built from them, so no real child starts and nothing sleeps.
"""
import io
import subprocess
import threading

from workers.services.scene_info import runner

GOOD_SCENE = {
    'scene_name': 'Shot', 'engine': 'CYCLES', 'engine_choice': 'CYCLES', 'frame_start': 0, 'frame_end': 48,
    'frame_current': -3, 'frame_step': 2, 'resolution_x': 1280, 'resolution_y': 720,
    'resolution_percentage': 50, 'fps': 30, 'fps_base': 1.001, 'eevee_samples': 64, 'cycles_samples': 37,
    'cycles_feature_set': 'EXPERIMENTAL', 'camera_name': 'CamMain', 'uses_compositor': False,
    'saved_with': '4.5', 'min_blender': '3.6', 'scene_count': 2, 'scene_names': ['Scene', 'Shot'],
    'external_files': 0, 'missing_files': [], 'missing_more': 0, 'outside_files': [], 'outside_unchecked': 0, 'warnings': [],
}


class FakeStdin:
    def __init__(self):
        self.written = b''
        self.closed = False

    def write(self, data):
        self.written += data

    def close(self):
        self.closed = True


class FakeProc:
    """A child that ends with ``code`` after ``runs`` waits, its stdout a ``BytesIO`` or a real pipe."""

    def __init__(self, code=0, stdout=b'', runs=0, stream=None):
        self.code, self.runs, self.pid = code, runs, 4242
        self.stdin = FakeStdin()
        self.stdout = stream if stream is not None else io.BytesIO(stdout)
        self.waits = 0
        self.killed = False

    def wait(self, timeout=None):
        self.waits += 1
        if self.waits <= self.runs and not self.killed:
            raise subprocess.TimeoutExpired('child', timeout)
        return self.code

    def poll(self):
        return self.code if self.killed or self.waits > self.runs else None


class Clock:
    def __init__(self, step):
        self.now, self.step = 0.0, step

    def __call__(self):
        self.now += self.step
        return self.now


def _kill(calls):
    def kill_tree(p):
        p.killed = True
        calls.append(('kill', p.pid))
    return kill_tree


def _hooks(proc, *, rss=0, step=1.0, limited=True, calls=None):
    calls = calls if calls is not None else []
    return runner.Hooks(
        argv=lambda: ['child', '--read-scene'],
        spawn=lambda argv: proc,
        make_job=lambda: ('job', True),
        assign=lambda job, p: limited,
        release=lambda job: calls.append(('release', job)),
        rss=rss if callable(rss) else (lambda p: rss),
        kill_tree=_kill(calls),
        clock=Clock(step),
        poll_seconds=0.0,
    )


def _read(proc, **kwargs):
    calls = []
    result = runner.read_scene('C:/x/scene.blend', 'blend', '', '4.5', hooks=_hooks(proc, calls=calls, **kwargs),
                               slots=threading.BoundedSemaphore(2))
    return result, calls

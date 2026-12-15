# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
BM-20, #497: the order in which ``accept_seeded_worker`` disables, accepts, waits for Blender, seeds
and enables a worker. The manager fetches Blender only for an accepted worker, so the wait must come
after Accept, and a disabled worker starts no benchmark of its own before the seed is in.
"""

from tests.e2e import benchmark_seed, enrollment_helpers, worker_process

ROW = {"id": 7, "uuid": "u-1", "approval": "pending", "verify_code": "ABCD"}


class _Answer:
    status_code = 200

    def __init__(self, body):
        self._body = body
        self.text = str(body)

    def raise_for_status(self):
        pass

    def json(self):
        return self._body


class _Session:
    def __init__(self, calls):
        self.calls = calls

    def get(self, url, **kwargs):
        return _Answer([ROW])

    def post(self, url, **kwargs):
        action = url.rstrip("/").rsplit("/", 1)[1]
        self.calls.append(action)
        return _Answer(dict(ROW, approval="accepted", disabled=action == "disable"))


def _run(monkeypatch, wait_blender):
    calls = []
    monkeypatch.setattr(enrollment_helpers, "resolve_worker_config_path", lambda d: d)
    monkeypatch.setattr(enrollment_helpers, "wait_for_worker_config", lambda p, timeout: {"worker_uuid": "u-1"})
    monkeypatch.setattr(benchmark_seed, "wait_for_blender_install", lambda d: calls.append("wait_blender"))
    monkeypatch.setattr(benchmark_seed, "live_devices", lambda env: [])
    monkeypatch.setattr(benchmark_seed, "seed_benchmarks", lambda db, wid, devices: calls.append("seed"))
    row = worker_process.accept_seeded_worker(_Session(calls), "https://m", "dir", {}, "db", wait_blender=wait_blender)
    return calls, row


def test_blender_wait_comes_after_accept_and_seed_before_enable(monkeypatch):
    calls, row = _run(monkeypatch, wait_blender=True)
    assert calls == ["disable", "accept", "wait_blender", "seed", "enable"]
    assert row["approval"] == "accepted"


def test_without_blender_wait_the_seed_comes_before_accept(monkeypatch):
    calls, _row = _run(monkeypatch, wait_blender=False)
    assert calls == ["seed", "accept"]

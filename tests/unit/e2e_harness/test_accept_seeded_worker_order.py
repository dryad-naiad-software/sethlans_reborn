# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
BM-20, #497: the order in which ``accept_seeded_worker`` disables, accepts, waits for Blender, reads the
live devices, waits for the worker's stored signature, seeds and enables a worker. The manager fetches
Blender only for an accepted worker, so the wait must come after Accept, and a disabled worker starts no
benchmark of its own before the seed is in. The signature wait guards against live devices computed from
a half-extracted Blender.
"""

import contextlib
import sqlite3

import pytest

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


def _run(monkeypatch, wait_blender, worker_proc=None, readers=None):
    calls = []
    readers = [] if readers is None else readers
    monkeypatch.setattr(enrollment_helpers, "resolve_worker_config_path", lambda d: d)
    monkeypatch.setattr(enrollment_helpers, "wait_for_worker_config", lambda p, **kwargs: {"worker_uuid": "u-1"})
    monkeypatch.setattr(benchmark_seed, "wait_for_reported_blender",
                        lambda s, url, uuid, read_output: calls.append("wait_blender") or readers.append(read_output))
    monkeypatch.setattr(benchmark_seed, "live_devices", lambda env: calls.append("live_devices") or [])
    monkeypatch.setattr(benchmark_seed, "wait_for_worker_signature", lambda db, wid, devs, sleep: calls.append("wait_sig"))
    monkeypatch.setattr(benchmark_seed, "seed_benchmarks", lambda db, wid, devices: calls.append("seed"))
    row = worker_process.accept_seeded_worker(_Session(calls), "https://m", "dir", {}, "db", wait_blender=wait_blender,
                                              worker_proc=worker_proc)
    return calls, row


def test_blender_wait_comes_after_accept_and_signature_wait_before_seed(monkeypatch):
    """BM-20: Blender is waited for after Accept; the signature wait sits between live devices and seed."""
    calls, row = _run(monkeypatch, wait_blender=True)
    assert calls == ["disable", "accept", "wait_blender", "live_devices", "wait_sig", "seed", "enable"]
    assert row["approval"] == "accepted"


def _db_with_signature(tmp_path, sig):
    path = tmp_path / "db.sqlite3"
    with contextlib.closing(sqlite3.connect(str(path))) as db:
        db.execute("CREATE TABLE workers_worker (id INTEGER PRIMARY KEY, benchmark_settings_sig TEXT)")
        db.execute("INSERT INTO workers_worker VALUES (7, ?)", (sig,))
        db.commit()
    return path


def test_signature_wait_fails_loudly_with_both_signatures(tmp_path):
    """BM-20: a worker that never stores the child's signature (half-extracted Blender, CI run) fails the wait."""
    now = [0.0]
    devices = [{"settings_sig": "child-sig"}, {"settings_sig": "child-sig"}]
    with pytest.raises(AssertionError) as error:
        benchmark_seed.wait_for_worker_signature(
            _db_with_signature(tmp_path, "worker-sig"), 7, devices, timeout=5,
            clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    assert "worker-sig" in str(error.value) and "child-sig" in str(error.value)


def test_signature_wait_returns_when_the_worker_stores_the_child_signature(tmp_path):
    """BM-20: matching signatures end the wait at once, and the seed may go ahead."""
    path = _db_with_signature(tmp_path, "same")
    assert benchmark_seed.wait_for_worker_signature(path, 7, [{"settings_sig": "same"}], timeout=0) == "same"


def test_without_blender_wait_the_seed_comes_before_accept(monkeypatch):
    calls, _row = _run(monkeypatch, wait_blender=False)
    assert calls == ["live_devices", "seed", "accept"]


class _Running:
    def poll(self):
        return None


@pytest.mark.parametrize("worker_proc", [_Running(), None], ids=["with_process", "without"])
def test_the_blender_wait_reads_the_given_workers_log(monkeypatch, worker_proc):
    """#227: with a worker process the wait gets its log reader; without one, none."""
    monkeypatch.setattr(worker_process, "peek_log_files", lambda proc: ("out", "err") if proc is worker_proc else None)
    readers = []
    _run(monkeypatch, wait_blender=True, worker_proc=worker_proc, readers=readers)
    if worker_proc is None:
        assert readers == [None]
    else:
        assert readers[0]() == "out\nerr"

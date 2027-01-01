# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``LoopRun.logs()`` carries the worker's own log (no process is started)."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.integration.launcher._loop_harness import LoopRun
from tests.integration.launcher.test_machine_loop_integration import _separate_manager_logs


def _run(tmp_path, monkeypatch):
    return LoopRun(tmp_path, monkeypatch)


def test_logs_include_worker_log_tails_under_root_and_configured_data_root(tmp_path, monkeypatch):
    """#468: a worker that stops shows its reason from worker.log (and worker.log.1), found under
    the harness root and under the data folder setup wrote to sethlans.ini; last 4000 characters."""
    run = _run(tmp_path / "root", monkeypatch)
    inside = run.root / "home" / "XDG_DATA_HOME" / "sethlans" / "worker" / "logs"
    inside.mkdir(parents=True)
    (inside / "worker.log").write_text("x" * 5000 + "BOOM inside", encoding="utf-8")
    (inside / "worker.log.1").write_text("rotated", encoding="utf-8")
    (inside / "worker.log.bak").write_text("ignored", encoding="utf-8")
    data = tmp_path / "data"
    (data / "logs").mkdir(parents=True)
    (data / "logs" / "worker.log").write_text("BOOM outside", encoding="utf-8")
    ini = run.settings_dir / "sethlans.ini"
    ini.write_text(ini.read_text(encoding="utf-8") + f"\n[paths]\ndata_dir = {data}\n", encoding="utf-8")

    text = run.logs()

    assert "--- worker log home/XDG_DATA_HOME/sethlans/worker/logs/worker.log\n" in text
    assert "--- worker log home/XDG_DATA_HOME/sethlans/worker/logs/worker.log.1\nrotated" in text
    assert "--- worker log logs/worker.log\nBOOM outside" in text
    assert "x" * 3989 + "BOOM inside" in text and "x" * 3990 not in text
    assert "ignored" not in text


def test_logs_skip_an_unreadable_worker_log(tmp_path, monkeypatch):
    """#468: logs() never raises; a worker.log whose read fails with OSError is skipped."""
    run = _run(tmp_path / "root", monkeypatch)
    (run.root / "worker.log").write_text("secret", encoding="utf-8")
    real = Path.read_text

    def failing(self, *args, **kwargs):
        if self.name == "worker.log":
            raise OSError("denied")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", failing)

    assert "secret" not in run.logs()


def test_logs_include_the_manager_log_with_secrets_redacted(tmp_path, monkeypatch):
    """#468: a failed wait shows the manager's own log tail, and no token, key or password in it."""
    run = _run(tmp_path / "root", monkeypatch)
    folder = run.manager_data / "logs"
    folder.mkdir(parents=True)
    key = "ABCD-EFGH-JKMN-PQRS"
    (folder / "manager.log").write_text(
        "Worker enrolled\n"
        f"enrollment_key={key} sbt_AbC123_-xyz\n"
        'body {"api_token": "0123456789abcdef0123", "password": "hunter2"}\n'
        "Authorization: Token 0123456789abcdef0123456789abcdef01234567\n"
        f"bare key {key.replace('-', '')} end\n"
        "invalid token: ConnectionRefusedError\n"
        "password:\nnext line stays\n"
        "Token validation failed\n"
        "Bearer abcdefgh12345678\n"
        "Authorization: Basic dXNlcjpwYXNz\n"
        + "token=" * 5000 + "\n", encoding="utf-8")

    text = run.logs()

    assert "--- manager log manager.log\nWorker enrolled" in text
    for secret in (key, key.replace("-", ""), "sbt_AbC123", "0123456789abcdef", "hunter2"):
        assert secret not in text
    assert "[redacted]" in text
    assert "invalid token: ConnectionRefusedError" in text
    assert "next line stays" in text and "Token validation failed" in text
    assert "abcdefgh12345678" not in text and "dXNlcjpwYXNz" not in text


def test_a_failed_wait_shows_the_other_manager_and_its_caddy(tmp_path, monkeypatch):
    """#468: a worker enrolls with a manager beside the loop, so that manager's state, log and Caddy
    join the error, masked; a log that cannot be read hides nothing else."""
    run = _run(tmp_path / "root", monkeypatch)

    def program(code, text):
        return SimpleNamespace(proc=SimpleNamespace(poll=lambda: code), output=lambda: text)

    manager = {"proc": program(None, "POST /api/enroll/ 200 password=hunter2"), "db": tmp_path / "none.sqlite3"}
    front = program(1, "bind: address already in use")
    run.extra_logs += [lambda: 1 / 0, lambda: _separate_manager_logs(manager, front)]

    with pytest.raises(AssertionError, match="no heartbeat") as error, run.explained():
        raise AssertionError("no heartbeat")

    note, = error.value.__notes__
    assert "ZeroDivisionError" in note and "database cannot be read" in note
    assert "manager still running\nPOST /api/enroll/ 200" in note and "hunter2" not in note
    assert "Caddy exited with code 1\nbind: address already in use" in note


def test_logs_that_cannot_be_collected_do_not_replace_the_error(tmp_path, monkeypatch):
    """#468: the failure of the wait stays the error raised when collecting the logs fails."""
    run = _run(tmp_path / "root", monkeypatch)
    monkeypatch.setattr(run, "logs", lambda: 1 / 0)

    with pytest.raises(AssertionError, match="no heartbeat") as error, run.explained():
        raise AssertionError("no heartbeat")

    assert "ZeroDivisionError" in error.value.__notes__[0]

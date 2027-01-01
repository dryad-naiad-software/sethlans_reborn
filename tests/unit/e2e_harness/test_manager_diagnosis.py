# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""#669: a failed wait for a worker shows the manager's side too, and no secret."""

import contextlib
import re
import sqlite3
from types import SimpleNamespace

import pytest

from tests import _farm_state
from tests.e2e import enrollment_helpers, worker_diagnosis, worker_process
from tests.e2e.log_capture import read_log_files

TOKEN = "0123456789abcdef0123456789abcdef01234567"
KEY = "ABCD-EFGH-JKMN-PQRS"
IN_USE = "listen tcp :35837: bind: address already in use"


@pytest.fixture
def process(tmp_path):
    """Makes a process as the harness sees it: its exit code and its two log files."""
    made = []

    def make(name, code=None, out="", err="", **attributes):
        logs = tuple(open(tmp_path / f"{name}.{stream}", "w") for stream in ("out", "err"))
        for log, text in zip(logs, (out, err)):
            log.write(text)
            log.flush()
        made.append(SimpleNamespace(pid=4242, poll=lambda: code, _log_files=logs, **attributes))
        return made[-1]

    yield make
    for proc in made:
        read_log_files(proc)


def _database(path, *rows):
    """A manager database with the columns the diagnosis reads."""
    with contextlib.closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE workers_worker (id, name, approval, user_id, boot_id,"
                           " first_seen, last_seen, disabled_at)")
        connection.executemany("INSERT INTO workers_worker VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
        connection.commit()
    return path


@pytest.fixture
def manager(process, tmp_path):
    database = _database(tmp_path / "db.sqlite3", (1, "node", "pending", 7, "b00t", "10:00", "10:01", None))
    return process("manager", out=f"enrollment_key={KEY}\nPOST /api/enroll/ 200", _db_path=database,
                   _caddy_proc=process("caddy", code=1, err=IN_USE))


class _Session:
    """The manager's worker list: ``answer`` is its rows, or the error of the request."""

    def __init__(self, answer, status=200):
        self.answer, self.status = answer, status

    def get(self, url, **kwargs):
        if isinstance(self.answer, Exception):
            raise self.answer
        return SimpleNamespace(status_code=self.status, raise_for_status=lambda: None, json=lambda: self.answer)


@pytest.fixture
def clock(monkeypatch):
    """Time that passes only in ``sleep``, for the wait under test alone."""
    now = [0.0]
    monkeypatch.setattr(worker_process, "time", SimpleNamespace(
        monotonic=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds)))
    return now


def test_an_early_exit_shows_both_sides_without_secrets(process, manager, clock):
    """#669: the wait ends at the first look, with the exit code, all three logs and the enrollment state."""
    worker = process("worker", code=1, out=f"Authorization: Token {TOKEN}\nsaid on stdout", err=IN_USE)

    with pytest.raises(worker_diagnosis.WorkerExited) as error:
        worker_process.wait_for_worker(_Session([]), "https://m", timeout=180, worker_proc=worker, manager_proc=manager)

    assert clock == [0.0]
    worker_side, (manager_side,) = str(error.value), error.value.__notes__
    assert "exited with code 1" in worker_side and "said on stdout" in worker_side and IN_USE in worker_side
    assert "manager (pid 4242): still running" in manager_side and "POST /api/enroll/ 200" in manager_side
    assert "manager's Caddy (pid 4242): exited with code 1" in manager_side and IN_USE in manager_side
    assert "id 1 'node': pending, has a token account: True, reported: True" in manager_side
    assert TOKEN not in worker_side and KEY not in manager_side


@pytest.mark.parametrize("session, said", [
    (_Session(ConnectionError("refused")), "refused"),
    (_Session([], status=503), "HTTP 503"),
], ids=["no_answer", "error_status"])
def test_a_timeout_names_the_last_request_error(manager, clock, session, said):
    """#669: a manager that refused every request is not reported as a worker that never came."""
    with pytest.raises(TimeoutError, match=f"within 4s .*{said}") as error:
        worker_process.wait_for_worker(session, "https://m", timeout=4, accept=False, manager_proc=manager)
    assert "Manager diagnosis:" in error.value.__notes__[0]


def test_a_failing_manager_diagnosis_does_not_hide_the_error():
    """#669: the original error is the one raised even when the manager's side cannot be read."""
    with pytest.raises(TimeoutError, match="original") as error:
        with worker_diagnosis.explained(None, SimpleNamespace()):
            raise TimeoutError("original")
    assert "the manager diagnosis itself failed" in error.value.__notes__[0]


def test_the_config_timeout_shows_no_token(tmp_path):
    """#669: the last content of the worker's config.json is shown without its token and password hash."""
    config = tmp_path / "config.json"
    config.write_text(f'{{"manager": {{"api_token": "{TOKEN}"}}, "worker": {{"ui_password_hash": "pbkdf2$abc"}}}}')
    ticks = iter([0.0, 0.0, 9.0])
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(enrollment_helpers, "time", SimpleNamespace(monotonic=lambda: next(ticks), sleep=lambda s: None))
        with pytest.raises(TimeoutError, match="api_token") as error:
            enrollment_helpers.wait_for_worker_config(config, timeout=5)
    assert TOKEN not in str(error.value) and "pbkdf2" not in str(error.value)


def test_a_log_is_masked_before_it_is_cut():
    """#669: a cut inside a token must not leave its second half readable."""
    assert TOKEN[20:] not in _farm_state.masked_tail(f"token {TOKEN} end", 24)


def test_no_worker_row_and_no_database_are_told_apart(tmp_path):
    """#669: an enrollment that never reached the manager differs from a manager that cannot be read."""
    assert "none, no enrollment" in _farm_state.enrolled_workers(_database(tmp_path / "db.sqlite3"))
    assert "cannot be read" in _farm_state.enrolled_workers(tmp_path / "missing.sqlite3")


def test_the_columns_read_are_the_managers_own():
    """#669: a renamed column would leave the next failure without its enrollment state."""
    from workers.models import Worker
    columns = {field.column for field in Worker._meta.concrete_fields}
    selected = re.match(r"SELECT (.*) FROM (\w+)", _farm_state._WORKERS_SQL)
    assert selected.group(2) == Worker._meta.db_table
    assert {column.split()[0] for column in selected.group(1).split(", ")} <= columns

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""#669: an E2E wait on a silent worker says whether it exited or hangs, and shows its output."""

import subprocess
import sys

import pytest

from tests.e2e import enrollment_helpers, worker_diagnosis, worker_process
from tests.e2e.log_capture import open_log_files, read_log_files


class _Worker:
    """A process as the harness sees it: ``poll``, the log files, and what a signal makes it write."""

    pid = 4242

    def __init__(self, log_dir, code=None, stacks=""):
        self.code, self.stacks, self.signals = code, stacks, []
        self._log_files = tuple(open(log_dir / name, "w") for name in ("out.log", "err.log"))
        for log, text in zip(self._log_files, ("said on stdout\n", "said on stderr\n")):
            log.write(text)
            log.flush()

    def poll(self):
        return self.code

    def send_signal(self, number):
        self.signals.append(number)
        with open(self._log_files[1].name, "a") as log:
            log.write(self.stacks)

    def wait(self, timeout=None):
        self.code = -6
        return self.code


class _Child:
    pid = 4343
    killed = False

    def name(self):
        return "caddy"

    def status(self):
        return "sleeping"

    def kill(self):
        self.killed = True


@pytest.fixture
def worker(tmp_path):
    made = []

    def make(**kwargs):
        made.append(_Worker(tmp_path, **kwargs))
        return made[-1]

    yield make
    for proc in made:
        read_log_files(proc)


@pytest.fixture
def no_sleep(monkeypatch):
    def sleep(seconds):
        raise AssertionError("the wait went on after the worker had exited")

    monkeypatch.setattr("time.sleep", sleep)


class _NoRows:
    def get(self, url, **kwargs):
        return type("Answer", (), {"raise_for_status": lambda self: None, "json": lambda self: []})()


def test_an_exited_worker_ends_the_enrollment_wait_with_code_and_output(worker, no_sleep, tmp_path):
    """#669: the config wait ends at once, with the exit code and both output tails."""
    with pytest.raises(worker_diagnosis.WorkerExited) as error:
        enrollment_helpers.wait_for_worker_config(tmp_path / "config.json", timeout=1000, worker_proc=worker(code=4))
    text = str(error.value)
    assert "exited with code 4" in text and "said on stdout" in text and "said on stderr" in text


def test_an_exited_worker_ends_the_row_wait_without_a_second_report(worker, no_sleep, monkeypatch):
    """#669: the wait for the manager's row ends too, and the exit is not reported twice."""
    monkeypatch.setattr(enrollment_helpers, "resolve_worker_config_path", lambda d: d)
    monkeypatch.setattr(enrollment_helpers, "wait_for_worker_config", lambda p, **kwargs: {"worker_uuid": "u-1"})
    with pytest.raises(worker_diagnosis.WorkerExited, match="code 1 .*its row") as error:
        worker_process.accept_seeded_worker(_NoRows(), "https://m", "dir", {}, "db", worker_proc=worker(code=1))
    assert not hasattr(error.value, "__notes__")


@pytest.mark.parametrize("wait", [
    lambda proc: worker_process._blender_wait_reader(proc)(),
    lambda proc: worker_process._sleep_while_running(proc)(3),
], ids=["blender", "signature"])
def test_an_exited_worker_ends_the_later_waits(worker, no_sleep, wait):
    """#669: the hooks of the Blender wait and the signature wait raise for an exited worker."""
    with pytest.raises(worker_diagnosis.WorkerExited, match="exited with code 3"):
        wait(worker(code=3))


@pytest.mark.parametrize("original", [TimeoutError("did not populate"), pytest.fail.Exception("Timeout >300s")],
                         ids=["wait_timeout", "pytest_timeout"])
def test_a_failure_with_a_running_worker_asks_for_its_stacks(worker, monkeypatch, original):
    """#669: the stacks, the output and the children join the unchanged error, and no child is left."""
    child = _Child()
    monkeypatch.setattr(worker_diagnosis, "STACK_SIGNAL", 6)
    monkeypatch.setattr(worker_diagnosis, "_children", lambda pid: [child])
    proc = worker(stacks="Fatal Python error: Aborted\n  in enroll\n")
    with pytest.raises(type(original)) as error:
        with worker_diagnosis.explained(proc):
            raise original
    assert error.value is original
    note = "\n".join(error.value.__notes__)
    log_part, stack_part = note.split("--- worker thread stacks ---")
    assert "still running" in log_part and "caddy(4343, sleeping)" in log_part and "said on stderr" in log_part
    assert "in enroll" in stack_part and "said on stderr" not in stack_part
    assert proc.signals == [6] and child.killed


def test_the_enrollment_wait_of_the_harness_is_explained(worker, monkeypatch):
    """#669: ``accept_seeded_worker`` hands its worker to the wait, and a timeout there carries the diagnosis."""
    proc = worker()

    def runs_out(path, timeout, worker_proc):
        raise TimeoutError(f"did not populate, right worker: {worker_proc is proc}")

    monkeypatch.setattr(worker_diagnosis, "STACK_SIGNAL", None)
    monkeypatch.setattr(worker_diagnosis, "_children", lambda pid: [])
    monkeypatch.setattr(enrollment_helpers, "resolve_worker_config_path", lambda d: d)
    monkeypatch.setattr(enrollment_helpers, "wait_for_worker_config", runs_out)
    with pytest.raises(TimeoutError, match="right worker: True") as error:
        worker_process.accept_seeded_worker(_NoRows(), "https://m", "dir", {}, "db", worker_proc=proc)
    assert "said on stderr" in error.value.__notes__[0]


def test_where_stacks_cannot_be_asked_for_the_worker_is_left_running(worker, monkeypatch):
    """#669: on Windows no signal is sent; the text says so and still carries the output."""
    monkeypatch.setattr(worker_diagnosis, "STACK_SIGNAL", None)
    monkeypatch.setattr(worker_diagnosis, "_children", lambda pid: [])
    proc = worker()
    text = worker_diagnosis.describe(proc)
    assert "not available on Windows" in text and "said on stdout" in text and proc.signals == []


def test_without_a_worker_process_the_error_is_as_before():
    """#669: a caller that passes no process gets the old failure, with nothing added."""
    with pytest.raises(TimeoutError, match="old text") as error:
        with worker_diagnosis.explained(None):
            raise TimeoutError("old text")
    assert not hasattr(error.value, "__notes__")


def test_a_failing_diagnosis_does_not_hide_the_error(worker, monkeypatch):
    """#669: the original error is the one raised even when the diagnosis breaks."""
    def broken(proc):
        raise OSError("no logs")

    monkeypatch.setattr(worker_diagnosis, "describe", broken)
    with pytest.raises(TimeoutError, match="original") as error:
        with worker_diagnosis.explained(worker()):
            raise TimeoutError("original")
    assert "diagnosis itself failed" in error.value.__notes__[0] and "no logs" in error.value.__notes__[0]


def test_the_worker_is_started_with_faulthandler(monkeypatch):
    """#669: without PYTHONFAULTHANDLER the signal would end the worker with no stacks."""
    started = {}

    class _Started:
        pid = 1

        def __init__(self, cmd, **kwargs):
            started.update(kwargs["env"])
            self.stdin = type("Pipe", (), {"close": lambda self: None})()

    monkeypatch.setattr(worker_process, "open_log_files", lambda prefix: (None, None))
    monkeypatch.setattr(worker_process.subprocess, "Popen", _Started)
    worker_process.start_worker({})
    assert started["PYTHONFAULTHANDLER"] == "1"


@pytest.mark.skipif(worker_diagnosis.STACK_SIGNAL is None, reason="no signal makes a Windows process write its stacks")
def test_a_real_stuck_process_writes_the_stack_it_is_stuck_in():
    """#669: the faulthandler path against a real child that never goes on."""
    code = ("import resource, sys\n"
            "resource.setrlimit(resource.RLIMIT_CORE, (0, resource.getrlimit(resource.RLIMIT_CORE)[1]))\n"
            "def stuck_here():\n    sys.stdin.read()\n"
            "print('ready', flush=True)\n"
            "stuck_here()\n")
    logs = open_log_files("stuck")
    with subprocess.Popen([sys.executable, "-X", "faulthandler", "-c", code], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=logs[1]) as proc:
        proc._log_files = logs
        try:
            assert proc.stdout.readline().strip() == b"ready"
            text = worker_diagnosis.describe(proc)
        finally:
            proc.kill()
            read_log_files(proc)
    assert "Fatal Python error: Aborted" in text and "in stuck_here" in text


@pytest.mark.parametrize("code, ends, said", [
    (9, True, "had exited with code 9"),
    (None, False, "did not end within 10 s of SIGABRT"),
], ids=["exited_meanwhile", "survives_the_signal"])
def test_the_diagnosis_says_how_the_worker_stands(worker, monkeypatch, code, ends, said):
    """#669: an exit found at failure time, and a worker the signal does not end, are both named."""
    monkeypatch.setattr(worker_diagnosis, "STACK_SIGNAL", 6)
    monkeypatch.setattr(worker_diagnosis, "_children", lambda pid: [])
    proc = worker(code=code)
    if not ends:
        def still_there(timeout=None):
            raise subprocess.TimeoutExpired("worker", timeout)

        proc.wait = still_there
    assert said in worker_diagnosis.describe(proc)

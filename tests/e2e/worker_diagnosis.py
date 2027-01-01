# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Why a worker went silent during an E2E wait (#669).

``fail_if_exited`` ends a wait as soon as the worker process has ended.
``explained`` adds to any other failure what the worker was doing: its
output (secrets masked) and, where the system allows it, the stack of every thread
(``start_worker`` sets ``PYTHONFAULTHANDLER``, so ``SIGABRT`` makes the
worker write them to stderr and end). Every failure, an exit too, also gets
the manager's side (``manager_diagnosis``) when the caller names the manager.
The original error stays as it is; the diagnosis is added to it as notes.
"""

import contextlib
import signal
import subprocess
import sys

import psutil

from tests._farm_state import mask, masked_tail
from tests.e2e import manager_diagnosis
from tests.e2e.log_capture import peek_log_files

TAIL_CHARS = 6000
STACK_CHARS = 40000
EXIT_WAIT_S = 10

# faulthandler cannot be asked for the stacks from outside on Windows.
STACK_SIGNAL = None if sys.platform == "win32" else signal.SIGABRT


class WorkerExited(AssertionError):
    """The worker process ended while the test was waiting for it."""


def output_tail(worker_proc):
    """The last part of the worker's stdout and stderr, each under its own heading."""
    parts = []
    for name, text in zip(("stdout", "stderr"), peek_log_files(worker_proc)):
        parts.append(f"--- worker {name} (last {TAIL_CHARS} characters) ---\n"
                     f"{masked_tail(text, TAIL_CHARS) or '(empty)'}")
    return "\n".join(parts)


def fail_if_exited(worker_proc, waiting_for):
    """Raise ``WorkerExited`` when the process has ended; nothing without a process."""
    if worker_proc is None:
        return
    code = worker_proc.poll()
    if code is not None:
        raise WorkerExited(f"the worker exited with code {code} while the test waited for {waiting_for}\n"
                           f"{output_tail(worker_proc)}")


def _children(pid):
    try:
        return psutil.Process(pid).children(recursive=True)
    except psutil.Error:
        return []


def _named(processes):
    """``name(pid, status)`` per process; no command lines, they may name secrets."""
    names = []
    for child in processes:
        try:
            names.append(f"{child.name()}({child.pid}, {child.status()})")
        except psutil.Error:
            names.append(f"?({child.pid}, gone)")
    return ", ".join(names) or "none"


def _thread_stacks(worker_proc, children):
    """Make the worker write its thread stacks and end; return what it wrote to stderr since."""
    if STACK_SIGNAL is None:
        return "Thread stacks are not available on Windows."
    before = len(peek_log_files(worker_proc)[1])
    worker_proc.send_signal(STACK_SIGNAL)
    try:
        worker_proc.wait(timeout=EXIT_WAIT_S)
        ending = "The worker was then ended with SIGABRT to get the stacks."
    except subprocess.TimeoutExpired:
        ending = f"The worker did not end within {EXIT_WAIT_S} s of SIGABRT."
    # Once the worker is gone the harness can no longer find what it had started.
    for child in children:
        with contextlib.suppress(psutil.Error):
            child.kill()
    stacks = mask(peek_log_files(worker_proc)[1][before:])[:STACK_CHARS]
    return f"{ending}\n--- worker thread stacks ---\n{stacks or '(nothing was written)'}"


def describe(worker_proc):
    """What the worker was doing when a wait failed."""
    code = worker_proc.poll()
    if code is not None:
        return f"Worker diagnosis: the worker had exited with code {code}.\n{output_tail(worker_proc)}"
    children = _children(worker_proc.pid)
    head = (f"Worker diagnosis: the worker (pid {worker_proc.pid}) was still running.\n"
            f"Its child processes: {_named(children)}")
    tail = output_tail(worker_proc)  # before the signal, so the stacks do not push the log out of it
    return f"{head}\n{tail}\n{_thread_stacks(worker_proc, children)}"


@contextlib.contextmanager
def explained(worker_proc, manager_proc=None):
    """Add the diagnosis of the worker and the manager to any failure inside the block; nothing without a process."""
    try:
        yield
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as error:  # pytest-timeout's failure is not an Exception
        if not isinstance(error, WorkerExited):  # which holds the worker's side already
            _add_note(error, "worker", describe, worker_proc)
        _add_note(error, "manager", manager_diagnosis.describe, manager_proc)
        raise


def _add_note(error, name, describe_process, proc):
    if proc is None:
        return
    try:
        error.add_note(describe_process(proc))
    except Exception as failure:  # noqa: BLE001 - the original error must stay the one raised
        error.add_note(f"(the {name} diagnosis itself failed: {failure!r})")

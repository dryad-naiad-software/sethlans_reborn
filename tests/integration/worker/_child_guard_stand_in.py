# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A stand-in worker for the guard's test (#640), run as its own program.

It starts stand-in children, hands them to ``child_guard`` and prints their
PIDs. Its one argument says what else it does; then it waits on stdin.
"""
import json
import os
import subprocess
import sys

import psutil

from sethlans_worker_agent import child_guard

if sys.platform != 'darwin':  # on a Mac nothing is patched
    child_guard.PLATFORM = 'darwin'

SLEEP = 'import time; time.sleep(120)'
# A child with a child of its own, whose PID it prints.
FAMILY = ('import subprocess, sys, time; '
          f'print(subprocess.Popen([sys.executable, "-c", {SLEEP!r}], stdout=subprocess.DEVNULL).pid, flush=True); '
          'time.sleep(120)')


def start(code=SLEEP, **kwargs):
    kwargs.setdefault('stdout', subprocess.DEVNULL)
    return subprocess.Popen([sys.executable, '-c', code], stdin=subprocess.DEVNULL, start_new_session=True, **kwargs)


def fill_pipe():
    for size in (4096, 512, 64, 8, 1):
        try:
            while os.write(child_guard._write_fd, b'\n' * size):
                pass
        except OSError:
            pass


def main(mode: str) -> None:
    parent = start(FAMILY, stdout=subprocess.PIPE)
    grandchild = int(parent.stdout.readline())
    first, unrelated = start(), start()
    for child in (parent, first):
        child_guard.add(child)
    report = {'parent': parent.pid, 'grandchild': grandchild, 'first': first.pid, 'unrelated': unrelated.pid,
              'guard': child_guard._guard.pid}
    if mode == 'replace':
        old = psutil.Process(report['guard'])
        old.suspend()
        fill_pipe()
        second = start()
        child_guard.add(second)
        report.update(second=second.pid, old_guard=report['guard'], guard=child_guard._guard.pid)
        try:
            old.resume()  # "continued": a guard still alive would now read what is in its pipe
        # #687: on Windows a guard that has ended can still be listed, and the resume is then refused with
        # AccessDenied. Nothing is hidden: the test checks that the old guard has ended, and a suspended one has not.
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    elif mode == 'normal':  # the children end first, as at a normal stop
        for child in (parent, first):
            child.kill()
            child.wait(timeout=10)
        # Not waited for: it is not this process's child, and on POSIX a zombie nobody collects never "ends".
        psutil.Process(grandchild).kill()
    print(json.dumps(report), flush=True)
    sys.stdin.read()


if __name__ == '__main__':
    main(sys.argv[1])

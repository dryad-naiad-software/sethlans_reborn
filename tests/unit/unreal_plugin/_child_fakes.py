# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fakes shared by the child process tests (tests 16 and 17): a clock, the status file's reader, a ``Popen`` and its
stdin.  Not a test module."""
import json


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def status_of(work):
    """The status file of a work folder (a ``pathlib.Path``) as a dictionary."""
    return json.loads((work / "status.json").read_text("utf-8"))


class FakeStdin:
    def __init__(self):
        self.written, self.closed = b"", False

    def write(self, data):
        self.written += data

    def flush(self):
        pass

    def close(self):
        self.closed = True


class FakePopen:
    """A child that has not exited until ``returncode`` is set; records terminate and kill."""

    made = []

    def __init__(self, argv, **kwargs):
        self.argv, self.kwargs, self.stdin = argv, kwargs, FakeStdin()
        self.returncode, self.calls = None, []
        FakePopen.made.append(self)

    def poll(self):
        return self.returncode

    def terminate(self):
        self.calls.append("terminate")

    def kill(self):
        self.calls.append("kill")
        self.returncode = -9

    def wait(self, timeout=None):
        self.calls.append("wait")
        return self.returncode

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#680: a wait for a moved-into-place file ends when the file can be read."""

import subprocess
from pathlib import Path

import pytest

from tests._moved_file import wait_for_text


class _Proc:
    def __init__(self, running=True):
        self.running, self.waits = running, 0

    def wait(self, timeout):
        self.waits += 1
        if self.running:
            raise subprocess.TimeoutExpired("stand-in", timeout)
        return 0


def test_a_refused_first_open_is_tried_again(tmp_path, monkeypatch):
    """#680: the file exists but the first open is refused; the next one gets the text."""
    path = tmp_path / "blender.pid"
    path.write_text("123", encoding="utf-8")
    real, refusals = Path.read_text, [PermissionError(13, "Permission denied")]

    def read_text(self, *args, **kwargs):
        if refusals:
            raise refusals.pop()
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    assert wait_for_text(path, _Proc(), 1) == "123"


def test_what_the_stand_in_wrote_just_before_its_end_is_read(tmp_path):
    """#680: a file that appears between the last look and the exit still counts."""
    path = tmp_path / "blender.pid"
    ending = _Proc(running=False)
    ending.wait = lambda timeout: path.write_text("123", encoding="utf-8")
    assert wait_for_text(path, ending, 1) == "123"


@pytest.mark.parametrize("error, why", [
    (FileNotFoundError(), "is not there"),
    (PermissionError(), "may not be opened"),
])
@pytest.mark.parametrize("running", [True, False], ids=["time-out", "stand-in-exited"])
def test_a_wait_that_gives_up_says_why(tmp_path, monkeypatch, error, why, running):
    """#680: the message names the missing or the refused file; an ended stand-in ends the wait at once."""
    def read_text(self, *args, **kwargs):
        raise error

    monkeypatch.setattr(Path, "read_text", read_text)
    proc = _Proc(running)
    with pytest.raises(AssertionError, match=why):
        wait_for_text(tmp_path / "blender.pid", proc, 1)
    assert proc.waits == (20 if running else 1)


def test_any_other_error_surfaces(tmp_path, monkeypatch):
    """#680: only a missing file and a refused open mean "not yet"."""
    def read_text(self, *args, **kwargs):
        raise OSError(5, "input/output error")

    monkeypatch.setattr(Path, "read_text", read_text)
    with pytest.raises(OSError, match="input/output"):
        wait_for_text(tmp_path / "blender.pid", _Proc(), 1)

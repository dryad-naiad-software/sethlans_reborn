# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``tools/check_tray_no_dock.py``: the check on a real Mac that the tray has no Dock icon (#368).

The tray process, macOS's answers and the clock are stand-ins; the real ones run in the
"Installed tray shows no Dock icon" step of ``build-installers.yml``.
"""

from __future__ import annotations

import json
import os
import subprocess
from types import SimpleNamespace

import pytest

import check_tray_no_dock as tool

PID = 703


class FakeTray:
    """A tray process: one round is one reading of its type. It logs its menu in round 3, and
    the state change one round after the check wrote it. ``end_at``: the round it ends in."""

    pid = PID

    def __init__(self, types, logs=True, end_at=None):
        self.types, self.logs, self.end_at = list(types), logs, end_at
        self.round = 0
        self.settings = None
        self.code = None
        self.stopped = []

    def start(self, command, env):
        self.command, self.settings = command, tool.Path(env["SETHLANS_SETTINGS_DIR"])
        return self

    def read(self, pid):
        assert pid == PID
        kind = self.types[min(self.round, len(self.types) - 1)]
        self.round += 1
        if self.round == self.end_at:
            self.code = 1
        if self.logs and self.round >= 3:
            self._log()
        return kind, f"answer {self.round}"

    def _log(self):
        state = json.loads((self.settings / "setup" / "launcher_state.json").read_text(encoding="utf-8"))["state"]
        log = self.settings / "logs" / "tray.log"
        log.parent.mkdir(exist_ok=True)
        lines = "Tray phase: STARTING\n" + ("Tray phase: STARTING -> STOPPING\n" if state == "STOPPING" else "")
        log.write_text(lines, encoding="utf-8")

    def poll(self):
        return self.code

    def terminate(self):
        self.stopped.append("terminate")

    def kill(self):
        self.stopped.append("kill")
        self.code = -9

    def wait(self, timeout):
        if self.code is None:
            self.code = -15
        return self.code


@pytest.fixture
def run(monkeypatch, tmp_path, capsys):
    """Run the tool on a :class:`FakeTray` with a clock that only its own waits move."""
    now = [0.0]
    monkeypatch.setattr(tool, "time", SimpleNamespace(
        monotonic=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds)))
    monkeypatch.setattr(tool, "WAIT_SECONDS", 2.0)

    def _run(tray):
        monkeypatch.setattr(tool.subprocess, "Popen", tray.start)
        code = tool.main(["bin/run_tray_helper", "--work-dir", str(tmp_path)], read=tray.read)
        return code, capsys.readouterr().out

    return _run


def test_a_menu_bar_tray_passes_after_both_points(run, tmp_path):
    """#368: a pass needs a reading after the menu is up and one after the event loop took the
    state change; the early readings are not enough. The tray is then ended, the folder gone."""
    tray = FakeTray([None, "BackgroundOnly", "UIElement"])
    code, out = run(tray)
    assert code == 0, out
    assert out.count("Menu-bar only (UIElement) after ") == 2
    assert tray.round == 6  # menu logged in 3 and seen in 4, state change logged in 5 and seen in 6
    assert [os.path.basename(part) for part in tray.command] == ["run_tray_helper"]
    assert tray.stopped == ["terminate"] and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("types", "rounds"), [
    (["BackgroundOnly", "Foreground", "UIElement"], 2),  # a flicker while the tray starts
    (["UIElement"] * 4 + ["Foreground"], 5),  # a Dock icon only once the event loop runs
])
def test_a_dock_icon_at_any_moment_fails(run, types, rounds):
    """#368: a Dock icon fails at once, also one that only flickers."""
    tray = FakeTray(types)
    code, out = run(tray)
    assert (code, tray.round, tray.stopped) == (1, rounds, ["terminate"])
    assert "FAIL: the tray has its own Dock icon and app menu: type 'Foreground'" in out


@pytest.mark.parametrize(("tray", "code", "message"), [
    (FakeTray(["UIElement"], end_at=4), 2, "ERROR: the tray ended early (exit code 1)"),
    (FakeTray([None]), 2, "ERROR: macOS does not list the tray"),
    (FakeTray(["UIElement"], logs=False), 2, "ERROR: the tray did not log 'Tray phase: STARTING'"),
    (FakeTray(["BackgroundOnly"]), 1, "FAIL: macOS gives the tray the type 'BackgroundOnly'"),
], ids=["ended", "not listed", "no log line", "other type"])
def test_what_was_not_seen_never_passes(run, tray, code, message):
    """#368: an early exit (macOS may still list an ended process), a process macOS does not
    list, a tray that never says its menu is up, and any other type all fail, in bounded time."""
    got, out = run(tray)
    assert got == code
    assert message in out and "OK:" not in out


def test_a_tray_that_cannot_be_ended_is_an_error(run, monkeypatch):
    """#368: a tray still there after the kill means "could not check" (exit 2); a traceback
    would exit 1, which says that macOS shows a Dock icon."""
    tray = FakeTray(["UIElement"])

    def never_ends(timeout):
        raise subprocess.TimeoutExpired("run_tray_helper", timeout)

    monkeypatch.setattr(tray, "wait", never_ends)
    code, out = run(tray)
    assert (code, tray.stopped) == (2, ["terminate", "kill"])
    assert "ERROR: " in out and "OK:" not in out


@pytest.mark.parametrize(("answer", "kind"), [
    ('"run_tray_helper" ASN:0x0-0x1a01a: \n    bundleID=[ NULL ] \n    pid = 703 type="UIElement" flavor=3 '
     'Version=[ NULL ]  fileType="APPL" creator="????" Arch=ARM64 \n    parentASN="Terminal" ASN:0x0-0x5005: ',
     "UIElement"),
    ('    pid = 703 !cgsConnection !signalled type="Foreground" flavor=3 fileType="APPL"', "Foreground"),
    ('    pid = 7031 type="UIElement" flavor=3', None),
    ('    pid = 703 type=[ NULL ]  flavor=3 fileType="APPL"', None),
    ("", None),
])
def test_the_type_is_read_for_this_process_only(answer, kind):
    """#368: ``lsappinfo info`` as macOS prints it, with and without the newer words before
    the type; another process's answer, or one with no type, is not an answer."""
    assert tool.parse_type(answer, PID) == kind


@pytest.mark.parametrize("problem", [FileNotFoundError("no lsappinfo"), subprocess.TimeoutExpired("lsappinfo", 15)])
def test_no_answer_from_lsappinfo_is_an_error(monkeypatch, problem):
    """#368: without an answer from macOS the check errors, it does not read "not listed"."""
    def refuse(*args, **kwargs):
        raise problem

    monkeypatch.setattr(tool.subprocess, "run", refuse)
    with pytest.raises(tool.CheckError, match="could not be asked"):
        tool.read_type(PID)


def test_the_environment_is_the_launchers(tmp_path):
    """#368: the tray gets what the launcher gives it, and nothing that would keep it out of
    the Dock for it."""
    env = tool.tray_env({"PATH": "/bin", "SETHLANS_DB_HOST": "db",
                         "QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM": "1"}, tmp_path)
    assert env.pop("SETHLANS_TRAY_IPC_SECRET")
    assert env == {"PATH": "/bin", "SETHLANS_SETTINGS_DIR": str(tmp_path),
                   "SETHLANS_SETTINGS_FILE": str(tmp_path / "sethlans.ini"),
                   "SETHLANS_LAUNCHER_PID": str(os.getpid())}

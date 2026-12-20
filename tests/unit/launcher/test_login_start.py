# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The per-user login entry on each OS (FR-AL-3, FR-AL-4, FR-AL-5).

Every input is injected: a fake registry, a temp home, a fake ``statvfs``;
nothing touches the real registry, home or LaunchAgents, and each case
runs on any OS.
"""
import os
import plistlib
from pathlib import Path, PurePosixPath

import pytest

from launcher import login_start
from launcher.login_start import linux, macos, windows
from launcher.login_start import result as res

PROGRAM = PurePosixPath("/Applications/Sethlans.app/Contents/MacOS/Sethlans")
WIN_PROGRAM = Path("C:/Program Files/Sethlans/sethlans.exe")


class FakeRegistry:
    def __init__(self, **values):
        self.values = {}
        for key, value in values.items():
            self.values[key] = value
        self.writes = 0

    def read(self, subkey, name):
        return self.values.get((subkey, name))

    def write(self, subkey, name, value):
        self.values[(subkey, name)] = value
        self.writes += 1

    def delete(self, subkey, name):
        return self.values.pop((subkey, name), None) is not None


def _call(enabled, platform, tmp_path, **kwargs):
    kwargs.setdefault("program", PROGRAM)
    return login_start.apply(enabled, env=kwargs.pop("env", {}), platform=platform, home=tmp_path,
                             frozen=True, **kwargs)


# --- skip conditions -------------------------------------------------------

@pytest.mark.parametrize("env, frozen", [
    ({}, False),
    ({"SETHLANS_SETTINGS_DIR": "/x"}, True),
    ({"SETHLANS_SETTINGS_FILE": "/x/sethlans.ini"}, True),
    ({"SETHLANS_LOGIN_START": "skip"}, True),
])
def test_skip_conditions_touch_nothing(tmp_path, env, frozen):
    """FR-AL-3: source, a custom settings location and SETHLANS_LOGIN_START=skip write and remove nothing."""
    entry = linux.desktop_path(tmp_path, {})
    entry.parent.mkdir(parents=True)
    entry.write_text("keep")

    result = login_start.apply(True, program=PROGRAM, env=env, platform="linux", home=tmp_path, frozen=frozen)

    assert result.status == res.SKIPPED and entry.read_text() == "keep"
    assert login_start.apply(False, program=PROGRAM, env=env, platform="linux", home=tmp_path,
                             frozen=frozen).status == res.SKIPPED and entry.exists()


def test_failure_is_a_result_not_an_exception(tmp_path):
    """FR-AL-3: an OS error becomes status failed with the tray reason."""
    blocker = tmp_path / "file"
    blocker.write_text("x")

    result = _call(True, "linux", blocker)

    assert result.status == res.FAILED and result.note.startswith("Could not set start at login: ")


# --- Windows ---------------------------------------------------------------

def test_windows_writes_then_leaves_an_equal_value_alone():
    """FR-AL-4: REG_SZ '"<program>" --no-browser' under Run\\Sethlans, rewritten only on a difference."""
    registry = FakeRegistry()

    first = windows.apply(True, WIN_PROGRAM, registry)
    second = windows.apply(True, WIN_PROGRAM, registry)

    assert (first.status, second.status) == (res.APPLIED, res.UNCHANGED) and registry.writes == 1
    assert registry.values[(windows.RUN_KEY, "Sethlans")] == f'"{WIN_PROGRAM}" --no-browser'
    registry.values[(windows.RUN_KEY, "Sethlans")] = '"C:/old/sethlans.exe" --no-browser'
    assert windows.apply(True, WIN_PROGRAM, registry).status == res.APPLIED and registry.writes == 2


def test_windows_remove_takes_only_our_value():
    """FR-AL-4: disabling deletes the Sethlans value and no other one."""
    registry = FakeRegistry()
    registry.values[(windows.RUN_KEY, "Sethlans")] = "x"
    registry.values[(windows.RUN_KEY, "Other")] = "y"

    assert windows.apply(False, WIN_PROGRAM, registry).status == res.REMOVED
    assert windows.apply(False, WIN_PROGRAM, registry).status == res.UNCHANGED
    assert list(registry.values) == [(windows.RUN_KEY, "Other")]


def test_windows_startup_apps_off_is_reported_and_never_written():
    """FR-AL-4: a disabled StartupApproved value is reported; that key is only read."""
    registry = FakeRegistry()
    registry.values[(windows.APPROVED_KEY, "Sethlans")] = bytes([3]) + bytes(11)

    result = windows.apply(True, WIN_PROGRAM, registry)

    assert result.note == res.NOTE_TURNED_OFF_WINDOWS
    assert registry.values[(windows.APPROVED_KEY, "Sethlans")] == bytes([3]) + bytes(11) and registry.writes == 1
    registry.values[(windows.APPROVED_KEY, "Sethlans")] = bytes([2]) + bytes(11)
    assert windows.apply(True, WIN_PROGRAM, registry).note == ""


# --- macOS -----------------------------------------------------------------

def _statvfs(readonly=False):
    return lambda path: type("S", (), {"f_flag": macos.ST_RDONLY if readonly else 0})()


def test_macos_writes_the_plist_once(tmp_path):
    """FR-AL-4: the LaunchAgent has the label, arguments, RunAtLoad, Aqua, no KeepAlive; mode 0600; no rewrite when equal."""
    first = macos.apply(True, PROGRAM, tmp_path, _statvfs())
    path = macos.plist_path(tmp_path)
    stamp = path.stat().st_mtime_ns
    second = macos.apply(True, PROGRAM, tmp_path, _statvfs())

    assert (first.status, second.status) == (res.APPLIED, res.UNCHANGED) and path.stat().st_mtime_ns == stamp
    assert plistlib.loads(path.read_bytes()) == {
        "Label": "com.dryadandnaiad.sethlans", "ProgramArguments": [str(PROGRAM), "--no-browser"],
        "RunAtLoad": True, "LimitLoadToSessionType": "Aqua"}
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
    assert list(path.parent.iterdir()) == [path]


def test_macos_remove_deletes_our_plist_only(tmp_path):
    """FR-AL-4: disabling removes our plist; another agent beside it stays."""
    macos.apply(True, PROGRAM, tmp_path, _statvfs())
    other = macos.plist_path(tmp_path).with_name("other.plist")
    other.write_text("x")

    assert macos.apply(False, PROGRAM, tmp_path, _statvfs()).status == res.REMOVED
    assert macos.apply(False, PROGRAM, tmp_path, _statvfs()).status == res.UNCHANGED
    assert other.exists()


@pytest.mark.parametrize("program, readonly", [
    (PurePosixPath("/private/var/folders/x/AppTranslocation/ABC/d/Sethlans.app/Contents/MacOS/Sethlans"), False),
    (PurePosixPath("/Volumes/Sethlans/Sethlans.app/Contents/MacOS/Sethlans"), True),
])
def test_macos_refuses_translocated_or_read_only_and_keeps_the_entry(tmp_path, program, readonly):
    """FR-AL-4: a DMG or quarantined copy is refused with the move-to-Applications note; an existing entry is untouched."""
    macos.apply(True, PROGRAM, tmp_path, _statvfs())
    before = macos.plist_path(tmp_path).read_bytes()

    result = macos.apply(True, program, tmp_path, _statvfs(readonly))

    assert result == res.Result(res.REFUSED, res.NOTE_MOVE_TO_APPLICATIONS)
    assert macos.plist_path(tmp_path).read_bytes() == before


# --- Linux -----------------------------------------------------------------

def test_linux_writes_the_autostart_file_in_xdg_config_home(tmp_path):
    """FR-AL-4: ${XDG_CONFIG_HOME}/autostart/sethlans.desktop with the fixed keys; a second call changes nothing."""
    env = {"XDG_CONFIG_HOME": str(tmp_path / "cfg")}
    first = linux.apply(True, PROGRAM, tmp_path, env)
    second = linux.apply(True, PROGRAM, tmp_path, env)

    text = (tmp_path / "cfg" / "autostart" / "sethlans.desktop").read_text()
    assert (first.status, second.status) == (res.APPLIED, res.UNCHANGED)
    assert text.splitlines() == [
        "[Desktop Entry]", "Type=Application", "Name=Sethlans", f"TryExec={PROGRAM}",
        f'Exec="{PROGRAM}" --no-browser', "X-GNOME-Autostart-enabled=true"]
    assert linux.desktop_path(tmp_path, {}) == tmp_path / ".config" / "autostart" / "sethlans.desktop"


def test_linux_exec_escapes_space_percent_dollar_and_backslash():
    """FR-AL-4: quoted Exec; a space stays inside the quotes, % is doubled, $ is backslash-escaped then
    the backslash is doubled at string level; TryExec is the bare path."""
    program = PurePosixPath("/opt/My Apps/100%/a$b/Sethlans")

    assert linux.exec_line_value(program) == '"/opt/My Apps/100%%/a\\\\$b/Sethlans" --no-browser'
    assert f"TryExec={program}\n" in linux.desktop_text(program)
    assert linux.exec_line_value(PurePosixPath('/a"b`c\\d')) == '"/a\\\\"b\\\\`c\\\\\\\\d" --no-browser'


@pytest.mark.parametrize("line", ["Hidden=true", "X-GNOME-Autostart-enabled=false"])
def test_linux_user_disabled_file_is_left_alone_and_reported(tmp_path, line):
    """FR-AL-4: a file the user turned off is not rewritten; the result says so."""
    path = linux.desktop_path(tmp_path, {})
    path.parent.mkdir(parents=True)
    path.write_text(f"[Desktop Entry]\n{line}\n")

    result = linux.apply(True, PROGRAM, tmp_path, {})

    assert result == res.Result(res.UNCHANGED, res.NOTE_TURNED_OFF_USER) and line in path.read_text()


def test_linux_remove_deletes_our_file_only(tmp_path):
    """FR-AL-4: disabling removes sethlans.desktop (even one the user turned off) and leaves the other files."""
    linux.apply(True, PROGRAM, tmp_path, {})
    other = linux.desktop_path(tmp_path, {}).with_name("other.desktop")
    other.write_text("x")

    assert linux.apply(False, PROGRAM, tmp_path, {}).status == res.REMOVED
    assert linux.apply(False, PROGRAM, tmp_path, {}).status == res.UNCHANGED
    assert other.exists()

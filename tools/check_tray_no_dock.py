# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Check on a real Mac that the tray never shows a Dock icon (#368). macOS only.

The launcher starts the tray as a bare program, so no Info.plist tells macOS
that it belongs in the menu bar only: the tray has to say so itself. This
starts the tray the way the launcher does (``launcher.components.start_tray``:
no arguments, the settings location, the launcher's PID and the IPC secret in
its environment), with a scratch settings folder, and asks macOS what kind of
application it is (``lsappinfo``).

A reading taken before Qt's application object exists would prove nothing, so
the type is read all the time and must be menu-bar only at two points the
tray's own log names:

1. ``Tray phase: STARTING``: written once Qt's application object is made and
   the first menu is given to the tray icon;
2. ``Tray phase: STARTING -> STOPPING``: this script changes the launcher's
   state file, and the tray's timer sees it. So Qt's event loop is running.

A Dock icon at any reading (about every 0.1 s), also before the first point,
fails at once. The tray having ended, or macOS not listing it, is a failure
too, never a pass. Only the process started here is ended.

Usage:
    python tools/check_tray_no_dock.py PATH/TO/run_tray_helper --work-dir DIR

Exit codes:
    0 = menu-bar only at both points, and no Dock icon at any reading
    1 = macOS gives the tray a Dock icon, or another type than menu-bar only
    2 = could not check (the tray did not start, ended early or wrote no such
        log line, or could not be ended; macOS does not list it; no lsappinfo)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from launcher.child_env import TRAY_SECRET_ENV  # noqa: E402
from shared import settings_file  # noqa: E402
from shared.launcher_names import LAUNCHER_PID_ENV, LAUNCHER_STATE_NAME  # noqa: E402

LSAPPINFO = "/usr/bin/lsappinfo"
LSAPPINFO_SECONDS = 15
# LaunchServices' names (lsappinfo(8), kLSApplicationTypeKey); the third is "BackgroundOnly".
MENU_BAR_ONLY = "UIElement"
DOCK_ICON = "Foreground"
# What shared/tray/app.py and app_phase.py log; the folder and file are launcher/logging_setup.py's.
LOG_FILE = Path("logs") / "tray.log"
MENU_UP = "Tray phase: STARTING"
LOOP_RUNS = "Tray phase: STARTING -> STOPPING"
WAIT_SECONDS = 60.0  # for each of the two points; the first start of a frozen program is slow
POLL_SECONDS = 0.1
STOP_SECONDS = 10.0

# What macOS says of a process: its type (None: not listed) and the answer as it was printed.
Reader = Callable[[int], tuple[Optional[str], str]]


class CheckError(Exception):
    """The check could not be made (exit 2)."""


class NotMenuBarOnly(Exception):
    """macOS treats the tray as something else than a menu-bar program (exit 1)."""


def parse_type(answer: str, pid: int) -> Optional[str]:
    """The application type in an ``lsappinfo info`` answer about ``pid``, else ``None``.

    The line reads ``pid = 703 type="Foreground" flavor=3 ...``, on newer systems with more
    words before ``type``. The PID must match, so another program's answer never counts.
    """
    match = re.search(rf'\bpid = {pid}\b.*?\btype="(\w+)"', answer)
    return match.group(1) if match else None


def read_type(pid: int) -> tuple[Optional[str], str]:
    """Ask macOS for the application type of ``pid`` (:data:`Reader`)."""
    try:
        done = subprocess.run([LSAPPINFO, "info", str(pid)], stdin=subprocess.DEVNULL, capture_output=True,
                              encoding="utf-8", errors="replace", timeout=LSAPPINFO_SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CheckError(f"{LSAPPINFO} could not be asked: {exc}") from exc
    return parse_type(done.stdout, pid), (done.stdout + done.stderr).strip()


def tray_env(base: Mapping[str, str], settings: Path) -> dict:
    """``base`` as the launcher gives it to the tray, with ``settings`` as the settings folder.

    Every other ``SETHLANS_*`` is left out, and Qt's own macOS switches: the tray must stay
    out of the Dock without help from outside.
    """
    env = {name: value for name, value in base.items() if not name.upper().startswith(("SETHLANS_", "QT_MAC_"))}
    env[settings_file.SETTINGS_DIR_ENV] = str(settings)
    env[settings_file.SETTINGS_FILE_ENV] = str(settings / settings_file.SETTINGS_FILENAME)
    env[LAUNCHER_PID_ENV] = str(os.getpid())  # the tray ends itself should this script be killed
    env[TRAY_SECRET_ENV] = secrets.token_urlsafe(32)
    return env


def write_state(settings: Path, state: str) -> None:
    """The launcher's state file, replaced whole as the launcher does."""
    folder = settings / settings_file.SETUP_SUBDIR
    folder.mkdir(parents=True, exist_ok=True)
    fresh = folder / f"{LAUNCHER_STATE_NAME}.new"
    fresh.write_text(json.dumps({"state": state, "port": None, "reason": None}), encoding="utf-8")
    os.replace(fresh, folder / LAUNCHER_STATE_NAME)


def _logged(log: Path, line: str) -> bool:
    try:
        return line in log.read_text(encoding="utf-8", errors="replace")
    except OSError:  # not there yet
        return False


def _give_up(logged: bool, line: str, kind: Optional[str], answer: str) -> Exception:
    """Why the wait ran out."""
    said = f"\nlsappinfo said:\n{answer or '(nothing)'}"
    if not logged:
        return CheckError(f"the tray did not log {line!r} within {WAIT_SECONDS:.0f} s")
    if kind is None:
        return CheckError(f"macOS does not list the tray as an application, so its type is not known{said}")
    return NotMenuBarOnly(f"macOS gives the tray the type {kind!r}, expected {MENU_BAR_ONLY!r}{said}")


def wait_menu_bar_only(proc: subprocess.Popen, log: Path, line: str, read: Reader) -> None:
    """Return once the tray logged ``line`` and a later reading says menu-bar only; else raise.

    In each round the log comes first and the exit check last: the type is never older than the
    line, and the entry of a process that has ended (macOS may still list it) never counts.
    """
    deadline = time.monotonic() + WAIT_SECONDS
    shown = ""
    while True:
        logged = _logged(log, line)
        kind, answer = read(proc.pid)
        code = proc.poll()
        if code is not None:
            raise CheckError(f"the tray ended early (exit code {code}), before {line!r} was checked")
        if (kind or "not listed") != shown:
            shown = kind or "not listed"
            print(f"Tray process {proc.pid}: application type {shown}", flush=True)
        if kind == DOCK_ICON:
            raise NotMenuBarOnly(f"the tray has its own Dock icon and app menu: type {kind!r}\n{answer}")
        if logged and kind == MENU_BAR_ONLY:
            print(f"Menu-bar only ({kind}) after {line!r}", flush=True)
            return
        if time.monotonic() >= deadline:
            raise _give_up(logged, line, kind, answer)
        time.sleep(POLL_SECONDS)


def stop(proc: subprocess.Popen) -> None:
    """End the tray started here, and nothing else."""
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(STOP_SECONDS)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(STOP_SECONDS)


def check(command: Sequence[str], settings: Path, read: Reader = read_type) -> None:
    """Start the tray with ``command`` and check it at both points (module doc); raises on a failure."""
    write_state(settings, "STARTING")
    try:
        proc = subprocess.Popen(list(command), env=tray_env(os.environ, settings))
    except OSError as exc:
        raise CheckError(f"the tray could not be started: {exc}") from exc
    try:
        wait_menu_bar_only(proc, settings / LOG_FILE, MENU_UP, read)
        write_state(settings, "STOPPING")
        wait_menu_bar_only(proc, settings / LOG_FILE, LOOP_RUNS, read)
    finally:
        stop(proc)


def main(argv: Optional[Sequence[str]] = None, read: Reader = read_type) -> int:
    parser = argparse.ArgumentParser(description="Fail if macOS gives the tray a Dock icon (#368).")
    parser.add_argument("tray", type=Path, help="the installed tray program, .../bin/tray_helper/run_tray_helper")
    parser.add_argument("--work-dir", type=Path, required=True, help="where the scratch settings folder is made")
    args = parser.parse_args(argv)
    try:
        with tempfile.TemporaryDirectory(prefix="tray-dock-", dir=args.work_dir,
                                         ignore_cleanup_errors=True) as scratch:
            check([str(args.tray)], Path(scratch).resolve(), read)
    except NotMenuBarOnly as exc:
        print(f"FAIL: {exc}", flush=True)
        return 1
    except (CheckError, OSError, subprocess.TimeoutExpired) as exc:  # a timeout: stop() could not end the tray
        print(f"ERROR: {exc}", flush=True)
        return 2
    print("OK: the tray is menu-bar only, with no Dock icon")
    return 0


if __name__ == "__main__":
    sys.exit(main())

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The end of the Windows session (issue #690), without ending one.

The real window is only ever made in a child process, which the test owns: the two messages Windows
sends go to that one window. The stop itself runs with a stand-in worker and manager (real processes).
"""

import json
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import psutil
import pytest

from launcher import components, machine_loop, quit_state
from launcher.loop_context import LoopContext
from tests._moved_file import wait_for_text

REPO = Path(__file__).resolve().parents[3]
TIMEOUT = 30  # only stops a broken run hanging
EXIT_CODE = 7
HOLD_SECONDS = 120.0  # the child must not live this long: its exit ends the hold

WINDOW_CHILD = """
import ctypes, json, os, sys, threading
from ctypes import wintypes
sys.path.insert(0, {repo!r})
from launcher import quit_state, session_end
from shared import hidden_window

session_end.SESSION_END_SECONDS = {hold}
pump, wait = hidden_window.pump, session_end._hold.wait
holding, over = threading.Event(), threading.Event()

def hold(seconds):
    holding.set()
    wait(seconds)
    over.set()

def report_then_pump(api):  # the window exists and is not pumped yet
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetProcessShutdownParameters.argtypes = [wintypes.LPDWORD, wintypes.LPDWORD]
    kernel32.GetProcessShutdownParameters.restype = wintypes.BOOL
    level, flags = wintypes.DWORD(), wintypes.DWORD()
    ok = kernel32.GetProcessShutdownParameters(ctypes.byref(level), ctypes.byref(flags))
    print(json.dumps(dict(pid=os.getpid(), ok=bool(ok), level=level.value, flags=flags.value)), flush=True)
    pump(api)

hidden_window.pump, session_end._hold.wait = report_then_pump, hold
session_end.start()
asked = quit_state.wait_or_quit({timeout}) and quit_state.session_ending()
sys.exit({code} if asked and holding.wait({timeout}) and not over.is_set() else 1)
"""

MANAGER = """
import http.server, os

class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.send_response(200)
        self.end_headers()
    def log_message(self, *args):
        pass

server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
with open("port.part", "w") as handle:
    handle.write(str(server.server_port))
os.replace("port.part", "port")
server.serve_forever()
"""

WORKER = """
import http.client, os, signal, sys, threading
sys.path[:0] = [{worker!r}, {repo!r}]
from sethlans_worker_agent import stop_watch

stopping = threading.Event()
signal.signal(signal.SIGTERM, lambda *_: stopping.set())
stop_watch.start(stopping.set, stopping)
os.chdir({folder!r})
open("ready.part", "w").close()
os.replace("ready.part", "ready")
if stopping.wait(120):
    manager = http.client.HTTPConnection("127.0.0.1", {port}, timeout=10)
    manager.request("POST", "/hand-back")
    with open("handed-back", "w") as handle:
        handle.write(str(manager.getresponse().status))
"""


def _kill_tree(proc):
    """Only what this test started."""
    try:
        processes = [psutil.Process(proc.pid), *psutil.Process(proc.pid).children(recursive=True)]
    except psutil.NoSuchProcess:
        processes = []
    for process in processes:
        try:
            process.kill()
        except psutil.NoSuchProcess:
            pass
    proc.wait(timeout=TIMEOUT)


def _top_level_windows(user32, pid, class_name):
    """The process's top-level windows of that class (``EnumWindows`` lists no other; Windows adds
    hidden ones of its own for text input)."""
    import ctypes
    from ctypes import wintypes

    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            name = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, name, 256)
            if name.value == class_name:
                found.append(hwnd)
        return True

    user32.EnumWindows(visit, 0)
    return found


def _user32():
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, wintypes.LPDWORD]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                           wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
    user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
    return user32


@pytest.mark.skipif(sys.platform != "win32", reason="Windows tells only Windows programs")
def test_windows_finds_the_window_and_the_launcher_exits_during_the_hold():
    """#690: a hidden top-level window and a raised level; the query stops nothing, the end does, and
    the process ends with its own code while its window thread still holds the answer."""
    import ctypes

    from launcher import session_end

    script = textwrap.dedent(WINDOW_CHILD).format(repo=str(REPO), hold=HOLD_SECONDS, timeout=TIMEOUT, code=EXIT_CODE)
    child = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
    try:
        info = json.loads(child.stdout.readline())
        user32 = _user32()
        [hwnd] = _top_level_windows(user32, info["pid"], session_end.CLASS_NAME)
        assert not user32.IsWindowVisible(hwnd)
        assert info["ok"] and (info["level"], info["flags"]) == (0x380, 1)

        def send(message, wparam):
            answer = ctypes.c_size_t(99)
            sent = user32.SendMessageTimeoutW(hwnd, message, wparam, 0, 0, TIMEOUT * 1000, ctypes.byref(answer))
            return bool(sent), answer.value

        assert send(session_end.WM_QUERYENDSESSION, 0) == (True, 1)
        assert send(session_end.WM_ENDSESSION, 0) == (True, 0)  # cancelled: the child goes on
        assert child.poll() is None

        started = time.monotonic()
        send(session_end.WM_ENDSESSION, 1)  # no answer to look at: the process ends first

        assert child.wait(timeout=TIMEOUT) == EXIT_CODE
        assert time.monotonic() - started < HOLD_SECONDS / 4
    finally:
        _kill_tree(child)
        child.stdout.close()


def test_the_worker_hands_its_job_back_before_the_manager_is_ended(mocker, monkeypatch, tmp_path):
    """#690: the real stop of everything, with a session deadline: the manager still answers the worker."""
    monkeypatch.setenv("SETHLANS_SETTINGS_DIR", str(tmp_path / "settings"))
    monkeypatch.setenv("SETHLANS_SETTINGS_FILE", str(tmp_path / "settings" / "sethlans.ini"))
    mocker.patch.object(components, "is_frozen", return_value=False)
    quit_state.reset_for_tests()
    manager = subprocess.Popen([sys.executable, "-c", MANAGER], cwd=tmp_path)
    procs = [manager]
    try:
        port = int(wait_for_text(tmp_path / "port", manager, TIMEOUT))
        script = tmp_path / "run_worker.py"
        script.write_text(textwrap.dedent(WORKER).format(
            worker=str(REPO / "worker"), repo=str(REPO), folder=str(tmp_path), port=port), encoding="utf-8")
        mocker.patch.object(components, "find_component_exe", return_value=script)
        worker = components.start_worker(tmp_path / "logs" / "worker-start.log")
        procs.append(worker)
        wait_for_text(tmp_path / "ready", worker, TIMEOUT)
        quit_state.request_session_end(time.monotonic() + TIMEOUT)

        machine_loop.stop_all(LoopContext(settings_dir=tmp_path / "settings", secret="secret", worker=worker,
                                          manager=manager, params_dir=tmp_path / "params"))

        assert (tmp_path / "handed-back").read_text(encoding="utf-8") == "200"
        assert worker.poll() == 0 and manager.poll() is not None
        assert not quit_state.left_to_windows()
    finally:
        quit_state.reset_for_tests()
        for proc in procs:
            _kill_tree(proc)

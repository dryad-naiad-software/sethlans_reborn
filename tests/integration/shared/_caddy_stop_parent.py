# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A Caddy supervisor's process, for ``test_caddy_stop_windows.py`` (issue #358).

Usage: ``_caddy_stop_parent.py <repo root> <caddy> <result.json> <console: yes|no>``

Runs a real Caddy on loopback twice and stops it, then writes what it saw.
It must be its own process: whether a supervisor has a console is decided when
it starts. It and its bystander handle no Ctrl+Break, so one that reaches
either of them ends it.
"""
import ctypes
import json
import socket
import subprocess
import sys
import time
import traceback
from pathlib import Path

GRACE_S = 5.0
READY_S = 20.0
CADDYFILE = """{{
    admin off
    auto_https off
}}
http://127.0.0.1:{port} {{
    bind 127.0.0.1
    respond ok
}}
"""


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_listening(port: int) -> None:
    deadline = time.monotonic() + READY_S
    while True:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            return
        except OSError:
            if time.monotonic() > deadline:
                raise


def _forget_std_handles() -> None:
    """Empty standard handles, as a windowed program started from the desktop has."""
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.SetStdHandle.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
    for which in (-10, -11, -12):
        kernel32.SetStdHandle(which & 0xFFFFFFFF, None)


def _start_and_stop(caddy: str, folder: Path) -> dict:
    from shared.caddy_supervisor import CaddySupervisor
    port = _free_port()
    supervisor = CaddySupervisor(
        binary_path=caddy, caddyfile_path=folder / "Caddyfile", caddyfile_renderer=CADDYFILE.format,
        template_kwargs={"port": port}, caddyfile_path_env="SETHLANS_TEST_NO_CADDYFILE",
        env_overlay_mapping={})
    supervisor.start()
    try:
        _wait_listening(port)
    finally:
        began = time.monotonic()
        supervisor.stop(timeout=GRACE_S)
        seconds = time.monotonic() - began
    return {"seconds": seconds, "exit_code": supervisor._process.poll()}


def _run(caddy: str, folder: Path, console: bool) -> dict:
    has_console = ctypes.WinDLL("kernel32").GetConsoleCP() != 0
    # With a console, the bystander shares it; without one, it gets its own.
    bystander = subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE,
        creationflags=0 if console else subprocess.CREATE_NO_WINDOW)
    try:
        if not console:
            _forget_std_handles()
        # Twice: a port change starts the next Caddy right after a stop.
        stops = [_start_and_stop(caddy, folder) for _ in range(2)]
        bystander.stdin.close()  # it ends by itself, with 0, unless the event ended it
        return {"has_console": has_console, "stops": stops, "bystander": bystander.wait(timeout=READY_S)}
    finally:
        bystander.kill()


if __name__ == "__main__":
    root, caddy_path, result_path, wants_console = sys.argv[1:]
    sys.path.insert(0, root)
    result = Path(result_path)
    try:
        found = _run(caddy_path, result.parent, wants_console == "yes")
    except Exception:
        found = {"error": traceback.format_exc()}
    result.write_text(json.dumps(found), encoding="utf-8")

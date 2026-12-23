# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What to say when a port that should be free is reported busy (issue #636).

Only for a failed assertion's message: it never changes the test's answer.
"""

from __future__ import annotations

import errno
import os
import shutil
import socket
import subprocess
import sys
import threading
import time

from shared import port_probe


def _bind_targets(os_name: str, platform: str) -> list[tuple[int, str]]:
    """The binds port_probe's any-address check does on this platform."""
    targets = [(socket.AF_INET, "0.0.0.0"), (socket.AF_INET6, "::")]
    if not (os_name == "nt" or platform.startswith("linux")):
        targets += [(socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")]
    return targets


def _bind_result(family: int, address: str, port: int) -> str:
    """``ok`` or the errno name; unlike the probe, every refusal is named."""
    try:
        with port_probe._new_socket(family) as sock:
            if family == socket.AF_INET6:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            sock.bind((address, port))
    except OSError as exc:
        return errno.errorcode.get(exc.errno, f"errno {exc.errno}")
    return "ok"


def _holders(port: int, os_name: str) -> str:
    """What ``lsof`` says about the port (this user's processes only, unless root)."""
    if os_name == "nt":
        return "not run on Windows"
    lsof = shutil.which("lsof")
    if lsof is None:
        return "not installed"
    try:
        done = subprocess.run([lsof, "-nP", f"-iTCP:{port}"], capture_output=True,
                              text=True, errors="replace", timeout=2)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"failed: {exc}"
    output = done.stdout.strip()
    if output:
        return "\n" + output
    return f"nothing listed (exit {done.returncode}) {done.stderr.strip()}".rstrip()


def _other_threads() -> str:
    """Each other thread and where it is now.

    Only another thread can start a child process while the test runs, so ``none``
    rules out a copied socket, however short the busy state was. A thread in
    subprocess's ``_execute_child`` is starting one at this moment.
    """
    names = {thread.ident: thread.name for thread in threading.enumerate()}
    return "".join(
        f"\n    {names.get(ident, ident)}: "
        f"{os.path.basename(frame.f_code.co_filename)}:{frame.f_lineno} {frame.f_code.co_name}"
        for ident, frame in sys._current_frames().items() if ident != threading.get_ident()
    ) or " none"


def _free_after(port: int, started: float, deadline: float) -> float | None:
    """Milliseconds from ``started`` until the port was free, None if still busy at ``deadline``."""
    while True:
        free = port_probe.port_is_free("0.0.0.0", port)
        elapsed = time.monotonic() - started
        if free:
            return elapsed * 1000
        if elapsed >= deadline:
            return None
        time.sleep(0.002)


def port_report(port: int, deadline: float = 2.0) -> str:
    """Why ``port`` may look busy: other threads, each bind, who holds it, when it came free."""
    started = time.monotonic()
    # What may last only milliseconds comes first.
    threads = _other_threads()
    binds = [f"  bind {address}: {_bind_result(family, address, port)}"
             for family, address in _bind_targets(os.name, sys.platform)]
    # A short wait before lsof: lsof is too slow to see a state this short, and
    # would hide how long it lasted.
    freed = _free_after(port, started, min(0.02, deadline))
    holders = "not run, the port was free again"
    if freed is None:
        holders = _holders(port, os.name)
        freed = _free_after(port, started, deadline)
    waited = "still busy" if freed is None else "free"
    elapsed = (time.monotonic() - started) * 1000 if freed is None else freed
    return "\n".join([f"port {port} reported busy (issue #636)", f"  other threads:{threads}",
                      *binds, f"  lsof: {holders}",
                      f"  port_is_free: {waited} when asked {elapsed:.0f} ms after the failure"])

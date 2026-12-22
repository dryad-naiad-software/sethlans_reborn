# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Windows consoles for the Caddy stop request (issue #358).

``CTRL_BREAK_EVENT``, which Caddy takes as an interrupt, only reaches a
process on the *sender's* console. ``CREATE_NO_WINDOW`` gives a child a new
console of its own, so a Caddy started with it never hears its supervisor.

* A supervisor with a console (a terminal, or the hidden one a child started
  with ``CREATE_NO_WINDOW`` has): Caddy shares it. No window opens.
* A supervisor without one (the windowed launcher): Caddy keeps its own
  hidden console, and the supervisor joins that one only to send the event.

The event goes to Caddy's own process group (``CREATE_NEW_PROCESS_GROUP``),
so the supervisor and anything else on the console never get it.

The Win32 names (kernel32: ``GetConsoleCP``, ``AttachConsole``,
``FreeConsole``, ``GetStdHandle``, ``SetStdHandle``) are looked up in one
place, :func:`_kernel32`, so tests can replace it. Windows only.
"""

from __future__ import annotations

import contextlib
import threading
from typing import Iterator

CREATE_NO_WINDOW = 0x08000000  # subprocess has it on Windows only
_STD_HANDLES = (0xFFFFFFF6, 0xFFFFFFF5, 0xFFFFFFF4)  # STD_INPUT/OUTPUT/ERROR_HANDLE as DWORDs

# A process has one console at a time. Held while it is on Caddy's, so no
# other thread takes that for its own console.
_console_lock = threading.Lock()


def _kernel32():
    import ctypes
    from ctypes import wintypes
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    dll.AttachConsole.argtypes = [wintypes.DWORD]
    dll.GetStdHandle.argtypes = [wintypes.DWORD]
    dll.GetStdHandle.restype = wintypes.HANDLE
    dll.SetStdHandle.argtypes = [wintypes.DWORD, wintypes.HANDLE]
    return dll


def _last_error() -> OSError:
    import ctypes
    return ctypes.WinError(ctypes.get_last_error())


def _has_console(kernel32) -> bool:
    return kernel32.GetConsoleCP() != 0  # 0: this process has no console


@contextlib.contextmanager
def spawn_flags() -> Iterator[int]:
    """The console flag to start Caddy with; start it inside the block."""
    with _console_lock:
        yield 0 if _has_console(_kernel32()) else CREATE_NO_WINDOW


@contextlib.contextmanager
def on_console_of(pid: int) -> Iterator[None]:
    """Run the block on the console of ``pid``; ``OSError`` when it cannot be joined.

    A process that has a console stays on it: Caddy was started there.
    """
    with _console_lock:
        kernel32 = _kernel32()
        if _has_console(kernel32):
            yield
            return
        # Joining a console fills empty standard handles, and leaving it does
        # not clear them: the next Popen would fail on the dead handles.
        saved = [(which, kernel32.GetStdHandle(which)) for which in _STD_HANDLES]
        if not kernel32.AttachConsole(pid):
            raise _last_error()
        try:
            for which, handle in saved:
                kernel32.SetStdHandle(which, handle)
            yield
        finally:
            kernel32.FreeConsole()

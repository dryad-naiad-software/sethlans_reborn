# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One hidden window and its message loop (Windows; issues #234, #690).

Used by the worker's session monitor (a message-only window) and by the
launcher's session-end window (top-level, because Windows tells only
top-level windows that the session ends). ``api`` is ``shared.win32_api``,
imported by the caller inside its Windows code path, so this module itself
imports on every system.

A window belongs to the thread that made it: :func:`run` makes it, runs its
loop and destroys it on the calling thread. The caller keeps ``callback``
(an ``api.WNDPROC``) in a variable of its own until then, or ctypes frees
the code Windows calls.
"""
from __future__ import annotations

import ctypes
from typing import Callable, Optional

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
HWND_MESSAGE = -3  # parent value that makes a message-only window


def create(api, class_name: str, callback, *, parent: Optional[int] = None, ex_style: int = WS_EX_NOACTIVATE):
    """Register the class and make the window, never shown; ``(hwnd, hinstance)``.

    ``parent`` is ``None`` for a top-level window or :data:`HWND_MESSAGE`.
    Raises ``OSError`` when either call fails; the class is unregistered
    again when the window could not be made.
    """
    hinstance = api.kernel32.GetModuleHandleW(None)
    wc = api.WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(api.WNDCLASSEXW)
    wc.lpfnWndProc = callback
    wc.hInstance = hinstance
    wc.lpszClassName = class_name
    if not api.user32.RegisterClassExW(ctypes.byref(wc)):
        raise ctypes.WinError(ctypes.get_last_error())
    hwnd = api.user32.CreateWindowExW(
        ex_style, class_name, class_name,
        0,  # style: not visible
        0, 0, 0, 0,  # x, y, w, h
        parent, None, hinstance, None,
    )
    if not hwnd:
        error = ctypes.get_last_error()
        api.user32.UnregisterClassW(class_name, hinstance)
        raise ctypes.WinError(error)
    return hwnd, hinstance


def destroy(api, class_name: str, hwnd, hinstance) -> None:
    """Destroy the window (if it still exists) and unregister its class; on the thread that made it."""
    if hwnd and api.user32.IsWindow(hwnd):
        api.user32.DestroyWindow(hwnd)
    api.user32.UnregisterClassW(class_name, hinstance)


def pump(api) -> None:
    """Dispatch this thread's messages until ``WM_QUIT`` or an error."""
    msg = api.MSG()
    while api.user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        api.user32.TranslateMessage(ctypes.byref(msg))
        api.user32.DispatchMessageW(ctypes.byref(msg))


def run(api, class_name: str, callback, *, parent: Optional[int] = None, ex_style: int = WS_EX_NOACTIVATE,
        on_created: Optional[Callable[[int], None]] = None) -> None:
    """Make the window, call ``on_created(hwnd)``, pump until its loop ends, then destroy it."""
    hwnd, hinstance = create(api, class_name, callback, parent=parent, ex_style=ex_style)
    try:
        if on_created is not None:
            on_created(hwnd)
        pump(api)
    finally:
        destroy(api, class_name, hwnd, hinstance)

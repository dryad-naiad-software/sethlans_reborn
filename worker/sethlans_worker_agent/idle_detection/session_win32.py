# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Windows session unlock detection via WM_WTSSESSION_CHANGE (FR-4c).

Creates a hidden message window on a dedicated daemon thread that
receives session change notifications from Windows. Each unlock is
counted; a YieldMonitor compares the count with the one at its render's
start.

All Win32 calls go through ``shared.win32_api``, which declares
``argtypes``/``restype`` for every function (issue #234: an undeclared
``CreateWindowExW`` overflowed on the 64-bit ``hInstance``); the window
itself is made and run by ``shared.hidden_window``.

On non-Windows platforms this module is a no-op -- all public
functions return harmless defaults.
"""
import ctypes
import logging
import sys
import threading

from shared import hidden_window

logger = logging.getLogger(__name__)

# Written by the pump thread only.
_unlock_count = 0

_pump_thread: threading.Thread = None
_started = False
_start_lock = threading.Lock()

CLASS_NAME = "SethlansSessionMonitor"

WM_WTSSESSION_CHANGE = 0x02B1
WTS_SESSION_UNLOCK = 0x8
NOTIFY_FOR_THIS_SESSION = 0


def unlock_count() -> int:
    """How often the session was unlocked since the worker started.

    A count and not an event (#705): an unlock before a render does not stop
    it, and one during two renders is seen by both.
    """
    return _unlock_count


def _note_unlock() -> None:
    global _unlock_count
    logger.info("Session unlock detected.")
    _unlock_count += 1


def start_session_monitor() -> None:
    """Start the hidden window message pump on a daemon thread.

    Safe to call on any platform; no-op on non-Windows.
    Must be called once at worker startup. Subsequent calls are ignored.
    """
    global _started, _pump_thread

    if sys.platform != "win32":
        return

    with _start_lock:
        if _started:
            return
        _started = True
        _pump_thread = threading.Thread(
            target=_win32_message_pump,
            name="session-monitor",
            daemon=True,
        )
        _pump_thread.start()
        logger.info("Windows session monitor started.")


def _make_wnd_proc(api):
    """Return the ``WNDPROC`` callback for the session monitor window.

    The caller must keep the returned object alive for as long as the
    window class is registered, or ctypes frees the thunk under Windows.
    """
    def wnd_proc(hwnd, msg, wparam, lparam):
        try:
            if msg == WM_WTSSESSION_CHANGE and wparam == WTS_SESSION_UNLOCK:
                _note_unlock()
            elif msg == hidden_window.WM_DESTROY:
                # Unregister before the window is gone, then end the pump.
                api.wtsapi32.WTSUnRegisterSessionNotification(hwnd)
                api.user32.PostQuitMessage(0)
                return 0
        except Exception:
            logger.exception("Session monitor window procedure failed.")
        return api.user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    return api.WNDPROC(wnd_proc)


def _win32_message_pump(on_ready=None) -> None:
    """The message-only window and its GetMessage/DispatchMessage loop.

    Runs on its daemon thread until the window is destroyed (which posts
    WM_QUIT). ``on_ready``, if given, is called with the HWND once the
    window exists and is registered for session notifications.
    """
    try:
        from shared import win32_api as api

        def register(hwnd):
            if not api.wtsapi32.WTSRegisterSessionNotification(
                hwnd, NOTIFY_FOR_THIS_SESSION,
            ):
                logger.warning(
                    "WTSRegisterSessionNotification failed (error %d).",
                    ctypes.get_last_error(),
                )
            logger.debug("Session monitor message pump running.")
            if on_ready is not None:
                on_ready(hwnd)

        callback = _make_wnd_proc(api)  # this frame keeps it alive while the window exists
        hidden_window.run(
            api, CLASS_NAME, callback,
            parent=hidden_window.HWND_MESSAGE,  # message-only window
            on_created=register,
        )
        logger.info("Windows session monitor stopped.")
    except Exception:
        logger.exception("Session monitor thread failed.")

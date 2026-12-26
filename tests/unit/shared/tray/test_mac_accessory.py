# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""``shared/tray/mac_accessory.py``: no Dock icon for the tray on macOS (#368).

The Objective-C runtime is a stand-in; ``tools/check_tray_no_dock.py`` checks the real
effect on a Mac. The order of the calls in the tray's start is in ``test_app.py``.
"""

from __future__ import annotations

import ctypes
import logging
import os

import pytest

from shared.tray import mac_accessory

VARIABLE = "QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM"
CLASS, APPLICATION = 0x1_0000_0010, 0x1_0000_0020  # pointers wider than 32 bits
SELECTORS = {b"sharedApplication": 0x1_0000_0030, b"setActivationPolicy:": 0x1_0000_0040}


class _Function:
    def __init__(self, call):
        self.call, self.restype, self.argtypes = call, ctypes.c_int, None  # ctypes' defaults

    def __call__(self, *args):
        assert len(self.argtypes) == len(args)
        return self.call(self, *args)


class FakeRuntime:
    """libobjc: like ``ctypes.CDLL``, item access makes a new function object each time."""

    def __init__(self, application=APPLICATION, accepted=True):
        self.application, self.accepted, self.sent = application, accepted, []
        self.objc_getClass = _Function(lambda f, name: {b"NSApplication": CLASS}[name])
        self.sel_registerName = _Function(lambda f, name: SELECTORS[name])

    def __getitem__(self, name):
        assert name == "objc_msgSend"
        return _Function(self._send)

    def _send(self, function, receiver, selector, *args):
        self.sent.append((receiver, selector, *args, function.restype, function.argtypes))
        return self.accepted if args else self.application


@pytest.fixture
def variable(monkeypatch):
    """Qt's variable is unset, and is again what it was after the test."""
    monkeypatch.setenv(VARIABLE, "")
    del os.environ[VARIABLE]


@pytest.fixture
def load(mocker):
    """Put a stand-in (or an error) where the Objective-C runtime is loaded."""
    def _load(runtime=None, error=None):
        return mocker.patch.object(mac_accessory.ctypes, "CDLL", return_value=runtime, side_effect=error)

    return _load


def _on(monkeypatch, platform):
    monkeypatch.setattr(mac_accessory.sys, "platform", platform)


def test_on_a_mac_the_tray_becomes_an_accessory(monkeypatch, variable, load, caplog):
    """#368: Qt is told to leave the process alone, and NSApplication gets policy 1 with the
    exact signatures (pointers whole, an NSInteger in, a BOOL out), which arm64 needs."""
    _on(monkeypatch, "darwin")
    runtime = FakeRuntime()
    load(runtime)
    mac_accessory.before_qapplication()
    assert os.environ[VARIABLE] == "1"
    mac_accessory.after_qapplication("cocoa")
    pointer = ctypes.c_void_p
    assert runtime.sent == [
        (CLASS, SELECTORS[b"sharedApplication"], pointer, [pointer, pointer]),
        (APPLICATION, SELECTORS[b"setActivationPolicy:"], 1, ctypes.c_bool, [pointer, pointer, ctypes.c_long]),
    ]
    for function in (runtime.objc_getClass, runtime.sel_registerName):
        assert (function.restype, function.argtypes) == (pointer, [ctypes.c_char_p])
    assert caplog.records == []


@pytest.mark.parametrize(("platform", "qt_platform", "sets_variable"), [
    ("win32", "windows", False), ("linux", "xcb", False), ("darwin", "offscreen", True),
])
def test_without_a_mac_menu_bar_nothing_is_touched(monkeypatch, variable, load, platform, qt_platform, sets_variable):
    """#368: nothing happens on Windows and Linux; Qt's offscreen platform on a Mac has no
    NSApplication, and none may be made for it."""
    _on(monkeypatch, platform)
    loaded = load(FakeRuntime())
    mac_accessory.before_qapplication()
    mac_accessory.after_qapplication(qt_platform)
    assert (VARIABLE in os.environ) is sets_variable
    loaded.assert_not_called()


@pytest.mark.parametrize(("runtime", "error", "reason"), [
    (None, OSError("no libobjc"), "no libobjc"),
    (FakeRuntime(application=None), None, "there is no NSApplication"),
    (FakeRuntime(accepted=False), None, "macOS refused the accessory policy"),
])
def test_a_failure_is_logged_once_and_never_stops_the_tray(monkeypatch, load, caplog, runtime, error, reason):
    """#368: a tray with a Dock icon is better than no tray; the log says why."""
    _on(monkeypatch, "darwin")
    load(runtime, error)
    with caplog.at_level(logging.DEBUG, logger=mac_accessory.logger.name):
        mac_accessory.after_qapplication("cocoa")
    assert [(r.levelname, reason in r.getMessage()) for r in caplog.records] == [("WARNING", True)]

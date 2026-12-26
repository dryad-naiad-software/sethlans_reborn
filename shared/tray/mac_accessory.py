# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""macOS: the tray lives in the menu bar only, with no Dock icon and no app menu (#368).

The launcher starts the tray as a bare program (and source runs start
Python), so no Info.plist with ``LSUIElement`` applies, and Qt turns such
a process into a regular application, Dock icon included, as soon as
``QApplication`` is created. Two steps around that call prevent it; both
do nothing on Windows and Linux:

* :func:`before_qapplication` sets the variable that makes Qt leave the
  process type alone, so the Dock icon does not even flicker. It stays
  set: Qt reads it again when its event loop starts, where it would
  otherwise pull the tray in front of what the person is doing.
* :func:`after_qapplication` gives the shared ``NSApplication`` the
  accessory policy: no Dock icon, but windows may be shown and take the
  keyboard. (A bare program starts as "prohibited", which may not.)

Checked in Qt 6.11.0's cocoa plugin (``qcocoaintegration.mm``,
``qcocoahelpers.mm``, ``qcocoaapplicationdelegate.mm``) and in AppKit's
``NSRunningApplication.h`` and ``NSApplication.h``.
``tools/check_tray_no_dock.py`` checks the effect on a real Mac.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys

logger = logging.getLogger(__name__)

# Qt tests only that it is not empty.
QT_KEEP_PROCESS_TYPE_ENV = "QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM"
COCOA_PLATFORM = "cocoa"  # Qt's platform with an NSApplication; "offscreen" has none
ACCESSORY = 1  # NSApplicationActivationPolicyAccessory
_OBJC_LIBRARY = "/usr/lib/libobjc.A.dylib"


def before_qapplication() -> None:
    """Call before ``QApplication`` is created (module doc)."""
    if sys.platform == "darwin":
        os.environ[QT_KEEP_PROCESS_TYPE_ENV] = "1"


def after_qapplication(platform_name: str) -> None:
    """Call right after ``QApplication`` is created, before anything is shown; never raises.

    :param platform_name: ``QApplication.platformName()``.
    """
    if sys.platform != "darwin" or platform_name != COCOA_PLATFORM:
        return
    try:
        _set_accessory_policy()
    except Exception as exc:  # noqa: BLE001 - the tray must run, with a Dock icon if need be
        logger.warning("Could not make the tray a menu-bar only program: %s", exc)


def _set_accessory_policy() -> None:
    """``[[NSApplication sharedApplication] setActivationPolicy:NSApplicationActivationPolicyAccessory]``."""
    objc = ctypes.CDLL(_OBJC_LIBRARY)
    get_class = objc.objc_getClass
    get_class.restype, get_class.argtypes = ctypes.c_void_p, [ctypes.c_char_p]
    selector = objc.sel_registerName
    selector.restype, selector.argtypes = ctypes.c_void_p, [ctypes.c_char_p]
    # objc_msgSend must be called with the exact signature of each method (on arm64 a wrong one
    # passes the arguments wrongly). Item access gives a new function object each time, so the
    # two signatures do not overwrite each other.
    get_object = objc["objc_msgSend"]
    get_object.restype, get_object.argtypes = ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_void_p]
    set_policy = objc["objc_msgSend"]
    set_policy.restype = ctypes.c_bool  # BOOL
    set_policy.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long]  # self, _cmd, NSInteger

    application = get_object(get_class(b"NSApplication"), selector(b"sharedApplication"))
    if not application:
        raise RuntimeError("there is no NSApplication")
    if not set_policy(application, selector(b"setActivationPolicy:"), ACCESSORY):
        raise RuntimeError("macOS refused the accessory policy")

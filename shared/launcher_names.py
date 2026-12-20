# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Names of the files the launcher and the tray share in the settings folder, stdlib only.

One source for the launcher (``launcher.single_instance``,
``launcher.tray_ipc``, ``launcher.setup_state``), the tray
(``shared.tray.ipc``, ``shared.tray.launcher_state``) and data removal
(``shared.data_removal``, FR-IN-5). It imports nothing, so the launcher
bundle (which leaves ``shared.tray`` out) and the tray bundle can both
carry it.
"""

# <settings>/.launcher.lock: the single-instance lock (FR-14b).
LAUNCHER_LOCK_NAME = ".launcher.lock"

# <settings>/<marker>: the tray's requests to the launcher (FR-20b).
MARKER_RESTART = ".restart_requested"  # Restart Manager (or all, from FAILED)
MARKER_RESTART_WORKER = ".restart_worker_requested"  # Restart Worker
MARKER_QUIT = ".quit_requested"
MARKER_RESET = ".reset_requested"
MARKER_LOGIN_START = ".login_start_requested"  # the Start at login item: target "on" or "off"

# <settings>/setup/launcher_state.json: the loop state the launcher writes for the tray.
LAUNCHER_STATE_NAME = "launcher_state.json"

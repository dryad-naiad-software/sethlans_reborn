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
MARKER_RESTART = ".restart_requested"  # Restart manager (or all, from FAILED)
MARKER_RESTART_WORKER = ".restart_worker_requested"  # Restart worker
MARKER_QUIT = ".quit_requested"
MARKER_RESET = ".reset_requested"
MARKER_LOGIN_START = ".login_start_requested"  # the Start at login item: target "on" or "off"

# How the launcher asks the worker to stop where terminate() would be a hard kill (issue #250):
# the worker is given the file's path in this variable and shuts down once the file exists.
WORKER_STOP_FILE_ENV = "SETHLANS_WORKER_STOP_FILE"
WORKER_STOP_FILE_NAME = "worker.stop"

# How the launcher names itself to the children that watch it (#610): the manager, setup mode, the
# worker and the tray. Each removes it once read.
LAUNCHER_PID_ENV = "SETHLANS_LAUNCHER_PID"

# <settings>/setup/launcher_state.json: the loop state the launcher writes for the tray.
LAUNCHER_STATE_NAME = "launcher_state.json"

# <settings>/setup/launcher_children.json: the launcher and the children it started (#610), so the
# next start can end what a crashed launcher left running.
LAUNCHER_CHILDREN_NAME = "launcher_children.json"

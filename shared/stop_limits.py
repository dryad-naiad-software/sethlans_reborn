# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""How long a child gets to stop, stdlib only (FR-21, #610)."""

# The launcher's own graces on Quit, before it kills (``launcher.cascade``); shorter while Windows
# ends the session (``launcher.quit_state.not_after``).
WORKER_GRACE_SECONDS = 30.0
MANAGER_GRACE_SECONDS = 3.0
TRAY_GRACE_SECONDS = 2.0

# How long a manager that was shut down in the web app waits for the launcher to stop this computer's
# worker first (#887): the worker's grace, the wait after a kill, and some room.
WEB_SHUTDOWN_LIMIT_SECONDS = WORKER_GRACE_SECONDS + 15.0

# A child whose launcher is gone holds itself to these (``shared.launcher_watch``);
# the manager's also covers setup mode.
ORPHAN_WORKER_LIMIT_SECONDS = 30.0
ORPHAN_MANAGER_LIMIT_SECONDS = 10.0

# How long a new start waits for what an earlier launcher left running to end by itself, before it
# kills it: longer than the longest limit above.
LEFTOVER_WAIT_SECONDS = 35.0

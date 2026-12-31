# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
"Shut down" in the web app: what the manager and what started it agree on (#887).

The launcher names a file, new for every manager start, in
:data:`REQUEST_FILE_ENV`. When an admin shuts Sethlans down, the manager
creates it. The launcher takes that as a quit: it stops the worker first,
which can still hand its render back, and then removes the file. That is the
manager's sign to stop by itself, in order, on every system. It ends with
``manager_exit_codes.EXIT_SHUT_DOWN``.

The container entrypoint sets :data:`IN_CONTAINER_ENV`: the container's restart
policy would start a manager that ends again, so there it refuses.

Stdlib only and Django-free.
"""
from __future__ import annotations

import os

REQUEST_FILE_ENV = "SETHLANS_MANAGER_SHUTDOWN_FILE"
IN_CONTAINER_ENV = "SETHLANS_MANAGER_IN_CONTAINER"


def in_container() -> bool:
    """True when the container entrypoint started this manager."""
    return os.environ.get(IN_CONTAINER_ENV) == "1"

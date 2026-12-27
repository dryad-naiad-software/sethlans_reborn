# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Starting Unreal on a system without Job Objects (UL-PROC-2).

``popen`` is ``subprocess.Popen`` in a session of its own, for which the
worker finds everything the program starts (``process_session``).

* **Linux:** the kernel ends the program with the worker, and nothing it
  starts can gain rights (``parent_death``). Where that cannot be set,
  nothing is started. **The calling thread must stay until the program has
  ended**; the runner supervises in the job's thread.
* **macOS:** the worker's guard process ends it (``child_guard``).

Only the program itself ends with the worker. What it started is removed at
the worker's next start (``orphans``).
"""
import os
import subprocess  # nosec B404 - list-form, shell=False
import sys

from sethlans_worker_agent import child_guard, parent_death
from sethlans_worker_agent.unreal_executor.runner_types import UnconfinedLaunchError

PLATFORM = sys.platform
REFUSED = "Could not make sure that Unreal ends together with the worker; refusing to run it."


def _confinement() -> dict:
    if PLATFORM != 'linux':
        return {}
    try:
        prctl = parent_death.load_prctl()
    except (OSError, AttributeError) as exc:
        raise UnconfinedLaunchError(REFUSED) from exc
    return {'preexec_fn': parent_death.die_with_parent_unprivileged(prctl, os.getpid())}


def popen(args, **kwargs) -> subprocess.Popen:
    """Start ``args``; raises ``UnconfinedLaunchError`` when the program could not be tied to the worker."""
    kwargs.update(_confinement(), start_new_session=True)
    try:
        process = subprocess.Popen(args, **kwargs)
    except subprocess.SubprocessError as exc:  # raised between fork and exec: the program never ran
        raise UnconfinedLaunchError(REFUSED) from exc
    child_guard.add(process)  # macOS only
    return process

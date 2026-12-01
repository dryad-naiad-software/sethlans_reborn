# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Discovery announcements for the manager Docker image (issue #416).

On a native install the launcher's poll thread
(:mod:`launcher.supervision`) starts the
:class:`~launcher.broadcaster_supervisor.BroadcasterSupervisor` once the
manager has published ``broadcaster_params.json``. The container
entrypoint has no launcher loop, so this class does the same job from
the entrypoint's own wait loop, with the same pieces:

* The manager publishes its params as it does natively. In the image
  ``SETHLANS_MANAGER_DATA_DIR`` is ``/data``, so the file lands in
  ``/data`` (writable) and
  :func:`~launcher.broadcaster_supervisor.broadcaster_params_dir`
  resolves to the same folder. The manager fills in the manager ID, the
  name (``SETHLANS_ENROLLMENT_NAME``), the address
  (``SETHLANS_ENROLLMENT_ADVERTISED_IP``, else the LAN address), the
  public port and the version.
* :meth:`ContainerBroadcaster.poll` runs once per pass of the wait loop
  and starts the broadcaster when the file appears, so it starts only
  after the manager is up.
* :meth:`ContainerBroadcaster.stop` stops it on shutdown.

A failure to start is logged once and not retried; the manager keeps
running (workers can still be given its address by hand).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from launcher.broadcaster_supervisor import (
    BROADCASTER_PARAMS_FILENAME,
    BroadcasterSupervisor,
    read_broadcaster_params,
)

logger = logging.getLogger("sethlans.container")

# The broadcaster sees a stop within a fraction of a second; keep its
# share of ``docker stop``'s 10 s small.
BROADCASTER_STOP_TIMEOUT = 1.0


class ContainerBroadcaster:
    """Start the broadcaster once the manager's params exist; stop it on shutdown.

    Used only from the entrypoint's main thread, so it needs no lock.
    """

    def __init__(self, params_dir: Path) -> None:
        self._params_dir = Path(params_dir)
        self._supervisor: Optional[BroadcasterSupervisor] = None
        self._gave_up = False

    def clear_stale_params(self) -> None:
        """Delete a params file an earlier container left in the volume.

        Called before the manager starts, so only the new manager's file
        can start the broadcaster (the native loop does the same).
        """
        target = self._params_dir / BROADCASTER_PARAMS_FILENAME
        try:
            target.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("Could not delete stale broadcaster params %s: %s", target, exc)

    def poll(self) -> None:
        """Start the broadcaster when the manager has published its params.

        Never raises: a failure is logged once and discovery stays off.
        """
        if self._supervisor is not None or self._gave_up:
            return
        try:
            params = read_broadcaster_params(self._params_dir)
            if params is None:
                return
            supervisor = BroadcasterSupervisor()
            supervisor.start_from_params(params)
        except Exception:
            self._gave_up = True
            logger.exception(
                "Could not start discovery announcements; the manager keeps "
                "running, and workers can still be given its address",
            )
            return
        self._supervisor = supervisor

    def stop(self) -> None:
        """Stop the broadcaster, if it runs; never raises."""
        supervisor, self._supervisor = self._supervisor, None
        if supervisor is None:
            return
        try:
            supervisor.stop(join_timeout=BROADCASTER_STOP_TIMEOUT)
        except Exception:
            logger.exception("Error stopping discovery announcements")

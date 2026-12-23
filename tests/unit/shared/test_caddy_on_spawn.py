# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Caddy supervisor tells of every process it spawns, for the launcher's record (#610)."""
import threading

import pytest

from shared.caddy_supervisor import CaddySupervisor
from shared.caddy_supervisor import supervisor as sup_mod


@pytest.mark.parametrize("fails", [False, True], ids=["told", "callback-fails"])
def test_every_spawn_and_respawn_is_told_with_no_lock_held(mocker, tmp_path, fails):
    """#610: the record takes its own lock; a failing callback leaves supervision as it is."""
    spawn = mocker.patch.object(sup_mod, "_proc").spawn
    spawn.side_effect = ["first", "second"]
    mocker.patch.object(sup_mod, "RESTART_BACKOFF_SECONDS", 0.0)
    told = []

    def _on_spawn(proc):
        told.append((proc, supervisor._process_lock.locked()))
        if fails:
            raise OSError("no")

    supervisor = CaddySupervisor(
        binary_path=tmp_path / "caddy", caddyfile_path=tmp_path / "Caddyfile", caddyfile_renderer=str,
        template_kwargs={}, caddyfile_path_env="UNUSED_ENV", env_overlay_mapping={}, on_spawn=_on_spawn,
    )
    stop = threading.Event()

    assert supervisor._spawn_locked(stop)
    assert supervisor._handle_crash(1, 0, stop)[2] is False

    assert told == [("first", False), ("second", False)]

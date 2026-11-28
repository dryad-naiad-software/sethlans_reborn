# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Mode vocabulary shared by the launcher and the tray.

The machine's mode is ``[setup] mode`` in ``sethlans.ini``: one of the
D14 names ``manager``, ``manager_worker`` or ``worker``
(``shared.settings_file.SETUP_MODES``). Launcher and tray code that
branches on the mode goes through :func:`normalize_topology` (or the
:func:`has_manager` / :func:`has_worker` predicates) instead of matching
raw strings (issue #210).

No fallback policy lives here: ``normalize_topology`` returns ``None``
for anything unknown and each caller decides how to fail.

Pure stdlib, no I/O: safe to import from the frozen launcher, the tray
helper and tests alike.
"""

from __future__ import annotations

from typing import Optional

TOPOLOGY_MANAGER = "manager"
TOPOLOGY_WORKER = "worker"
TOPOLOGY_BOTH = "manager_worker"

CANONICAL_TOPOLOGIES = frozenset(
    {TOPOLOGY_MANAGER, TOPOLOGY_WORKER, TOPOLOGY_BOTH},
)

_MANAGER_BEARING = frozenset({TOPOLOGY_MANAGER, TOPOLOGY_BOTH})
_WORKER_BEARING = frozenset({TOPOLOGY_WORKER, TOPOLOGY_BOTH})


def normalize_topology(value: object) -> Optional[str]:
    """Return *value* when it is a D14 mode name, else ``None``.

    Non-string input (``None``, numbers, dicts from a malformed file)
    yields ``None``; callers decide their own fallback.
    """
    if not isinstance(value, str):
        return None
    return value if value in CANONICAL_TOPOLOGIES else None


def has_manager(value: object) -> bool:
    """True when *value* names a mode that runs the manager."""
    return normalize_topology(value) in _MANAGER_BEARING


def has_worker(value: object) -> bool:
    """True when *value* names a mode that runs the worker."""
    return normalize_topology(value) in _WORKER_BEARING


__all__ = [
    "CANONICAL_TOPOLOGIES",
    "TOPOLOGY_BOTH",
    "TOPOLOGY_MANAGER",
    "TOPOLOGY_WORKER",
    "has_manager",
    "has_worker",
    "normalize_topology",
]

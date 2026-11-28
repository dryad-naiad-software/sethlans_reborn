# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Unit tests for ``shared/topology.py`` (issue #210).

The launcher and the tray branch on ``[setup] mode`` (the D14 names
``manager`` / ``manager_worker`` / ``worker``) through these helpers, so
both must map every mode the same way.
"""

from __future__ import annotations

import pytest

from shared import topology as topo
from shared.settings_file import SETUP_MODES


class TestNormalizeTopology:

    def test_every_setup_mode_is_known(self):
        """Contract with ``sethlans.ini``: every D14 mode is recognized, and nothing else."""
        assert topo.CANONICAL_TOPOLOGIES == SETUP_MODES
        for value in SETUP_MODES:
            assert topo.normalize_topology(value) == value

    @pytest.mark.parametrize(
        "raw",
        ["", "universe", "worker_only", "manager+worker", "MANAGER", " worker", None, 3, ["worker"]],
    )
    def test_unknown_or_non_string_returns_none(self, raw):
        """The old wizard spellings are unknown now; callers decide how to fail."""
        assert topo.normalize_topology(raw) is None


class TestPredicates:

    @pytest.mark.parametrize(
        ("raw", "manager", "worker"),
        [
            ("manager", True, False),
            ("worker", False, True),
            ("manager_worker", True, True),
            ("", False, False),
            (None, False, False),
        ],
    )
    def test_has_manager_and_has_worker(self, raw, manager, worker):
        assert topo.has_manager(raw) is manager
        assert topo.has_worker(raw) is worker


class TestNoFailOpenHelper:

    def test_no_default_resolver_exported(self):
        """The fail-open ``resolve_topology`` helper was removed; each caller
        decides how to fail on an unknown topology."""
        assert not hasattr(topo, "resolve_topology")

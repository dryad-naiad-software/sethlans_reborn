# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
#522: the Caddy test harness picked its two extra ports with separate ``free_port()`` calls, so one
could equal the public port, the upstream port or the other, and ``render_manager_caddyfile`` then
refused ("must all be distinct"). ``spare_ports`` must skip taken ports and repeats.
"""

from tests.integration.manager.setup_mode import caddy_ports


def test_spare_ports_skip_taken_and_repeated_ports(mocker):
    """#522: a picker that first returns the public port, the upstream port and a repeat still yields distinct ports."""
    mocker.patch.object(caddy_ports, "_given", set())
    picks = iter([8080, 9000, 7001, 7001, 8080, 7002])
    mocker.patch.object(caddy_ports, "claim_port", side_effect=lambda port, held: next(picks))

    ports = caddy_ports.spare_ports(2, {8080, 9000})

    assert ports == [7001, 7002]

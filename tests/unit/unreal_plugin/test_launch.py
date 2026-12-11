# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The launch mode rule (UP-PL-3): the plugin starts only in an interactive editor."""
import pytest

PROBE_COMMANDLET = ('"D:/Scratch/Host/Host.uproject" -run=pythonscript -script="x.py" -unattended -nullrhi '
                    '-stdout -log')


@pytest.mark.parametrize("line, expected", [
    (PROBE_COMMANDLET, False),
    ('"D:/Scratch/Host/Host.uproject" -log -RenderOffscreen -game', False),
    ('"D:/Scratch/Host/Host.uproject" -game -RenderOffscreen', False),
    ('"D:/My Projects/Host/Host.uproject" -log', True),
    ('-GAME', False), ('-run=x', False), ('"-game"', False), ('-server', False),
    ('ResavePackagesCommandlet', False), ('/unattended', False),
    ('/game', True), ('/run=x', True), ('-ExecCmds="x -game"', True), ('-gameplay', True),
    ('-unattendedX', True), ('-ResavePackagesCommandlet', True), ('/ResavePackagesCommandlet', False),
    ('"-run=x"', False), ('-ExecCmds="-unattended"', True), ('-a"b c" -game', False),
])
def test_interactive_editor_reads_the_line_as_the_engine_does(plugin, line, expected):
    """UP-PL-3: -game, -server, -run=, a *Commandlet token, unattended and RenderOffscreen anywhere; the rest is
    an editor."""
    assert plugin.core("launch").interactive_editor(line) is expected

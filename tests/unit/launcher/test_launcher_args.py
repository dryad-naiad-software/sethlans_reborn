# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.launcher_args` (FR-LN-5, FR-UA-8, FR-IN-5, FR-RS-5)."""

from __future__ import annotations

import pytest

from launcher.launcher_args import parse_args


@pytest.mark.parametrize("argv", [
    pytest.param(["--setup-file", "a.ini"], id="setup-file"),
    pytest.param(["--setup-file", "a.ini", "--setup-only", "--setup-result", "r.json"], id="installer-form"),
    pytest.param(["--setup-file", "a.ini", "--no-browser"], id="setup-file-then-start"),
    pytest.param(["--remove-data"], id="remove-data"),
    pytest.param(["--remove-data", "--remove-data-result", "r.json"], id="remove-data-with-result"),
])
def test_accepted_forms(argv):
    """FR-LN-5, FR-IN-5: the unattended and uninstall forms parse."""
    args = parse_args(argv, "0")
    assert (args.setup_file, args.remove_data) == (
        "a.ini" if "--setup-file" in argv else None, "--remove-data" in argv)


@pytest.mark.parametrize("argv, message", [
    pytest.param(["--setup-only"], "--setup-only needs --setup-file", id="setup-only-alone"),
    pytest.param(["--setup-result", "r.json"], "--setup-result needs --setup-file", id="result-alone"),
    pytest.param(["--setup-file", " "], "--setup-file needs the path", id="empty-setup-file"),
    pytest.param(["--setup-file", "a.ini", "--setup-result", ""], "--setup-result needs the path", id="empty-result"),
    pytest.param(["--setup-file", "a.ini", "--reset-setup"], "a reset never applies", id="setup-file-with-reset"),
    pytest.param(["--remove-data", "--setup-file", "a.ini", "--reset-setup"],
                 "--remove-data cannot be combined with --setup-file, --reset-setup", id="remove-data-with-others"),
    pytest.param(["--remove-data-result", "r.json"], "--remove-data-result needs --remove-data", id="removal-result-alone"),
])
def test_combinations_that_make_no_sense_are_usage_errors(argv, message, capsys):
    """FR-LN-5, FR-RS-5: a refused combination exits 2 with the reason before anything runs."""
    with pytest.raises(SystemExit) as stopped:
        parse_args(argv, "0")
    assert stopped.value.code == 2
    assert message in capsys.readouterr().err

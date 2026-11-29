# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The launcher's command line (FR-LN-5, FR-UA-5, -8, FR-IN-5, FR-RS).

* ``--setup-file <path>`` runs unattended setup; ``--setup-only`` and
  ``--setup-result <file>`` need it.
* ``--remove-data`` removes this account's data and exits; it takes no
  setup or reset flag. ``--remove-data-result <file>`` needs it.
* ``--setup-file`` with ``--reset-setup`` is refused: a reset never
  applies an answers file (FR-RS-5), and the two together would.

A refused combination is an ``argparse`` usage error: the message on
stderr and exit 2, before anything is read, locked or written.
"""
from __future__ import annotations

import argparse
from typing import Optional


def _given(*flags) -> list:
    return [flag for flag, on in flags if on]


def argument_problem(args: argparse.Namespace) -> Optional[str]:
    """Why these arguments make no sense together, or ``None``."""
    if args.remove_data:
        given = _given(("--setup-file", args.setup_file is not None), ("--setup-only", args.setup_only),
                       ("--setup-result", args.setup_result is not None), ("--reset-setup", args.reset_setup))
        if given:
            return f"--remove-data cannot be combined with {', '.join(given)}"
        if args.remove_data_result is not None and not args.remove_data_result.strip():
            return "--remove-data-result needs the path of the result file"
        return None
    if args.remove_data_result is not None:
        return "--remove-data-result needs --remove-data"
    if args.setup_file is None:
        needs = _given(("--setup-only", args.setup_only), ("--setup-result", args.setup_result is not None))
        return f"{', '.join(needs)} needs --setup-file" if needs else None
    if not args.setup_file.strip():
        return "--setup-file needs the path of the answers file"
    if args.setup_result is not None and not args.setup_result.strip():
        return "--setup-result needs the path of the result file"
    if args.reset_setup:
        return "--setup-file cannot be combined with --reset-setup: a reset never applies an answers file"
    return None


def parse_args(argv, version: str) -> argparse.Namespace:
    """Parse ``argv``; a refused combination exits 2 with the reason (module doc)."""
    p = argparse.ArgumentParser(description="Sethlans — Distributed Blender Rendering")
    p.add_argument("--version", action="version", version=f"Sethlans {version}")
    p.add_argument("--no-browser", action="store_true",
                   help="Do not open a browser window on startup.")
    p.add_argument("--print-url", action="store_true",
                   help="Print the application URL and skip browser auto-open.")
    p.add_argument("--reset-setup", action="store_true",
                   help="Reset setup (keeps all data), then start setup. "
                        "Refused while Sethlans runs: use Reset in the tray.")
    p.add_argument("--setup-file", metavar="PATH",
                   help="Set up from this answers file, with no setup page, then start Sethlans.")
    p.add_argument("--setup-only", action="store_true",
                   help="With --setup-file: exit after setup (for installers).")
    p.add_argument("--setup-result", metavar="FILE",
                   help="With --setup-file: write the result as JSON to this new file.")
    p.add_argument("--remove-data", action="store_true",
                   help="Remove this account's Sethlans data (for uninstallers), then exit. "
                        "Refused while Sethlans runs.")
    p.add_argument("--remove-data-result", metavar="FILE",
                   help="With --remove-data: write what was removed and left as JSON to this new file.")
    args = p.parse_args(argv)
    problem = argument_problem(args)
    if problem:
        p.error(problem)
    return args

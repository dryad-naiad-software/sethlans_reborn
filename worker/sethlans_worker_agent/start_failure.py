# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The one line a worker prints to stderr before a fatal start-up exit (#489).

The launcher keeps the worker's stderr in ``logs/worker-start.log`` and shows
the last ``[ERROR]`` line as the reason the worker stopped, on setup mode's
unauthenticated health answer too. So the text is fixed and holds no secret
(no key, password or token); the detail stays in the CRITICAL log line.
"""
import sys

ERROR_PREFIX = "[ERROR]"


def report(reason: str) -> None:
    """Print ``[ERROR] <reason>`` as one line to stderr and flush."""
    one_line = " ".join(str(reason).split())
    print(f"{ERROR_PREFIX} {one_line}", file=sys.stderr, flush=True)

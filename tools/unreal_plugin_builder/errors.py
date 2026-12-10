# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The two ways the plugin build ends early (UP-BLD-3): refused before anything ran, or failed."""


class BuildRefused(Exception):
    """The tool will not start (exit 2): a different engine build, a missing pin, an unsafe folder."""


class BuildFailed(Exception):
    """A build, check or load test failed (exit 1)."""

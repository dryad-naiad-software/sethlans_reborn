# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What the worker's ``unreal_capabilities`` report and the manager that reads it have to agree on.

One place for both: a number or name changed on one side alone would make
the manager store the whole report as empty.
"""

# ``system``: the operating system the worker renders Unreal jobs on.
WINDOWS, LINUX = 'windows', 'linux'
# ``refused_assets``: at most this many ids; a worker that refuses more reports Unreal as off.
MAX_REFUSED_ASSETS = 100

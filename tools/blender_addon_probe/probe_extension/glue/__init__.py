# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The ``glue`` subpackage of the stand-in add-on; ``ADDON_PACKAGE`` as BA-AD-3 has it."""

GLUE_PACKAGE = __package__
ADDON_PACKAGE = __package__.rpartition(".")[0]

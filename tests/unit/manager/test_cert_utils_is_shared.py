# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``sethlans_manager.cert_utils`` is the shared module itself, whose tests are ``tests/unit/shared/test_cert_utils_*``."""

import importlib

import shared.cert_utils


def test_the_manager_name_is_the_shared_module():
    assert importlib.import_module('sethlans_manager.cert_utils') is shared.cert_utils

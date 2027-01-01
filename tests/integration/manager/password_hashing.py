# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A cheap password hasher for the manager tests.  Not a test module.

Most of them sign in as an admin, and the real hasher is slow on purpose.
Tests about the stored hash itself keep the product's own setting: their
module or folder defines a fixture of the same name that does nothing.
``tests/unit/manager/test_password_hasher_setting.py`` checks that setting.
"""

import pytest


@pytest.fixture(autouse=True)
def fast_hashing(settings):
    """These tests need a password that works, not one that is expensive to guess.

    A test here cannot have a parameter called ``settings``: it would stand in for the fixture this one uses,
    and the test stops at setup with "object has no attribute 'PASSWORD_HASHERS'". Give it another name.
    """
    settings.PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']

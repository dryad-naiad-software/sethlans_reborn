# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The manager's own password hasher setting; the manager's integration tests replace it with a cheap one."""
from django.conf import global_settings, settings
from django.contrib.auth.hashers import make_password


def test_the_manager_stores_passwords_with_the_strong_default_hasher():
    """FR-FS-1, UR-SI-1: PBKDF2-SHA256 with at least 1,000,000 rounds, and no weaker hasher is accepted beside it."""
    algorithm, rounds = make_password('quartz-Lantern-5150').split('$')[:2]

    assert algorithm == 'pbkdf2_sha256' and int(rounds) >= 1_000_000
    assert settings.PASSWORD_HASHERS == global_settings.PASSWORD_HASHERS

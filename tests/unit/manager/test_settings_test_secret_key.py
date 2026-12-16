# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The pytest process loads the manager settings without the real secret key (#529)."""
from django.conf import settings


def test_settings_secret_key_comes_from_pytest_ini_not_the_per_user_folder():
    """#529: the key is the test-only one from ``pytest.ini``.

    Without it the settings import in the pytest process called
    ``load_or_create_secret_key`` on the real per-user identity folder,
    reading (or creating) the installed manager's key. The persisted key
    is random, so only the env value can match this prefix.
    """
    assert settings.SECRET_KEY.startswith("pytest-only-key-529-")

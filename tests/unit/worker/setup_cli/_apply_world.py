# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Constants and the request builder shared by the ``--setup-apply`` tests."""

PASSWORD = 'correct-horse-battery'
KEY = 'QX7M-4F9K-2PBR-N8TW'
MANAGER_ID = '00000000-0000-0000-0000-000000000042'
FINGERPRINT = 'ab' * 32
ENROLL_PAIRS = [('manager.api_token', 'token-from-the-manager'), ('manager.cert_fingerprint', FINGERPRINT),
                ('manager.manager_id', MANAGER_ID), ('manager.host', 'manager.example'), ('manager.port', 8080)]


def _request(**changes):
    value = {'compute': 'gpu', 'cards': ['0000:23:00.0'], 'combine': False, 'unreal_enabled': True,
             'ui_password': PASSWORD, 'manager_url': 'https://manager.example:8080', 'enrollment_key': KEY,
             'manager_name': 'Studio'}
    value.update(changes)
    return {name: field for name, field in value.items() if field is not _DROP}


_DROP = object()

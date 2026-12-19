# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for the manager's version check: the software version validator
(FR-VC-3), the serializer's ``version_status`` (FR-VC-4) and the manager's
own ``__version__`` (#538).
"""

from types import SimpleNamespace
from unittest import mock

import pytest

import sethlans_manager
from shared.version import get_version
from workers.serializers.workers import WorkerSerializer
from workers.views.heartbeat_validators import validate_software_version


class TestValidateSoftwareVersion:

    @pytest.mark.parametrize('value', ['0.1.0', '1.2.3-rc.1'])
    def test_plain_versions_are_kept(self, value):
        """FR-VC-3: a short plain version string is stored as sent."""
        assert validate_software_version(value) == value

    @pytest.mark.parametrize('value', [
        '', '1.0\n', 'x' * 33, None, 1, ['1.0'],
    ], ids=['empty', 'newline', 'too-long', 'none', 'int', 'list'])
    def test_anything_else_becomes_empty(self, value):
        """FR-VC-3: a bad value, a trailing newline or a non-str stores ``''``."""
        assert validate_software_version(value) == ''


class TestVersionStatus:

    @pytest.mark.parametrize('reported, expected', [('2.0.0', 'same'), ('1.9.0', 'different'), ('', 'unknown')])
    def test_exact_comparison_with_the_managers_version(self, reported, expected):
        """FR-VC-4: same on equality, different otherwise (no older/newer), unknown when empty."""
        with mock.patch('workers.serializers.workers.get_version', return_value='2.0.0'):
            status = WorkerSerializer().get_version_status(SimpleNamespace(software_version=reported))
        assert status == expected


def test_manager_version_is_the_shared_version():
    """#538: ``sethlans_manager.__version__`` is ``shared.version.get_version()``."""
    assert sethlans_manager.__version__ == get_version()

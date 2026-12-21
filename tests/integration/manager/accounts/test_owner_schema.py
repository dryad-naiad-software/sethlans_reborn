# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-OW-1: owner_username is in the OpenAPI schema of a project, but optional (admins only)."""
import pytest
from drf_spectacular.generators import SchemaGenerator


@pytest.mark.django_db
def test_owner_username_is_a_property_of_a_project_but_not_required():
    """UR-OW-1: the server drops owner_username for non-admins, so the schema must not require it."""
    component = SchemaGenerator().get_schema(request=None, public=True)['components']['schemas']['ProjectDetail']

    assert 'owner_username' in component['properties']
    assert 'owner_username' not in component.get('required', [])

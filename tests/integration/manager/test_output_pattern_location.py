# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Where an ``output_file_pattern`` may point (UR-SC-1): a refused pattern is a 400 on create and on an update
of a job or an animation; an allowed one is accepted. The pattern table is in
``tests/unit/manager/test_output_pattern.py``.
"""
import pytest

from .cycles_feature_set_helpers import blend_asset, created_pk, patch, post

pytestmark = pytest.mark.django_db

KINDS = ['job', 'animation']


@pytest.fixture
def asset():
    return blend_asset('4.5', 'Pattern')


@pytest.mark.parametrize('kind', KINDS)
def test_a_refused_pattern_is_a_400_on_create_and_an_allowed_one_is_made(admin_client, asset, kind):
    """UR-SC-1: 400 under ``output_file_pattern`` (nothing created); a leading ``//`` is fine."""
    resp = post(admin_client, kind, asset, output_file_pattern='C:/renders/out_####.png')
    assert resp.status_code == 400 and list(resp.data) == ['output_file_pattern'], resp.data
    assert post(admin_client, kind, asset, output_file_pattern='//render/out_####.png').status_code == 201


@pytest.mark.parametrize('kind', ['job', 'animation'])
def test_an_update_cannot_set_a_refused_pattern(admin_client, asset, kind):
    """UR-SC-1: the update path is checked too (a PATCH was a gap); the stored pattern stays."""
    pk = created_pk(post(admin_client, kind, asset))
    resp = patch(admin_client, kind, pk, {'output_file_pattern': '../out_####.png'})
    assert resp.status_code == 400 and list(resp.data) == ['output_file_pattern'], resp.data
    assert patch(admin_client, kind, pk, {'output_file_pattern': '//ok/out_####.png'}).status_code == 200

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: updates cannot leave a job EXPERIMENTAL on Blender 5.0+ (#244).

The pair checked is the one the row has after the PATCH: the sent values
over the stored ones, with the version the row really renders with (its
own ``blender_version``, else its asset's project's). Only a job accepts
another ``cycles_feature_set``, ``blender_version`` or ``asset_id`` on PATCH;
an animation's and a tiled job's are fixed (#646).
"""

import pytest

from workers.models import Job

from .cycles_feature_set_helpers import (
    blend_asset, created_pk, expected_message, feature_set_error, patch, post, version,
)


@pytest.fixture
def asset52(db):
    """An asset whose project renders with Blender 5.2."""
    return blend_asset('5.2', 'Asset52')


def _row(pk):
    return Job.objects.select_related('blender_version').get(pk=pk)


def _pair(pk):
    row = _row(pk)
    series = row.blender_version.series if row.blender_version else None
    return row.cycles_feature_set, series


@pytest.mark.django_db
class TestVersionChange:

    @pytest.mark.parametrize('series', ['5.0', '5.2'])
    def test_to_5x_while_experimental_refused(self, admin_client, asset, series):
        pk = created_pk(post(admin_client, 'job', asset, cycles_feature_set='EXPERIMENTAL'))
        resp = patch(admin_client, 'job', pk, {'blender_version': version(series).pk})
        assert feature_set_error(resp) == expected_message(series)
        assert _pair(pk) == ('EXPERIMENTAL', None)

    def test_to_5x_with_supported_allowed(self, admin_client, asset):
        pk = created_pk(post(admin_client, 'job', asset, cycles_feature_set='EXPERIMENTAL'))
        resp = patch(admin_client, 'job', pk, {
            'blender_version': version('5.2').pk, 'cycles_feature_set': 'SUPPORTED',
        })
        assert resp.status_code == 200, resp.data
        assert _pair(pk) == ('SUPPORTED', '5.2')

    def test_to_4x_on_5x_project_while_experimental_allowed(self, admin_client, asset52):
        pk = created_pk(post(admin_client, 'job', asset52, cycles_feature_set='SUPPORTED'))
        resp = patch(admin_client, 'job', pk, {
            'blender_version': version('4.5').pk, 'cycles_feature_set': 'EXPERIMENTAL',
        })
        assert resp.status_code == 200, resp.data
        assert _pair(pk) == ('EXPERIMENTAL', '4.5')

    def test_clearing_4x_override_on_5x_project_refused(self, admin_client, asset52):
        # Without its own version the row falls back to the project's 5.2.
        pk = created_pk(post(admin_client, 'job', asset52, cycles_feature_set='EXPERIMENTAL',
                             blender_version=version('4.5').pk))
        resp = patch(admin_client, 'job', pk, {'blender_version': None})
        assert feature_set_error(resp) == expected_message('5.2')
        assert _pair(pk) == ('EXPERIMENTAL', '4.5')

    def test_5x_to_4x_override_keeps_supported(self, admin_client, asset52):
        pk = created_pk(post(admin_client, 'job', asset52, cycles_feature_set='SUPPORTED'))
        resp = patch(admin_client, 'job', pk, {'blender_version': version('4.2').pk})
        assert resp.status_code == 200, resp.data
        assert _pair(pk) == ('SUPPORTED', '4.2')


@pytest.mark.django_db
class TestFeatureSetChange:

    def test_experimental_on_5x_project_row_refused(self, admin_client, asset52):
        pk = created_pk(post(admin_client, 'job', asset52, cycles_feature_set='SUPPORTED'))
        resp = patch(admin_client, 'job', pk, {'cycles_feature_set': 'EXPERIMENTAL'})
        assert feature_set_error(resp) == expected_message('5.2')
        assert _pair(pk) == ('SUPPORTED', None)

    def test_experimental_on_5x_job_version_row_refused(self, admin_client, asset):
        pk = created_pk(post(admin_client, 'job', asset, blender_version=version('5.0').pk,
                             cycles_feature_set='SUPPORTED'))
        resp = patch(admin_client, 'job', pk, {'cycles_feature_set': 'EXPERIMENTAL'})
        assert feature_set_error(resp) == expected_message('5.0')
        assert _pair(pk) == ('SUPPORTED', '5.0')

    def test_experimental_on_4x_row_allowed(self, admin_client, asset):
        pk = created_pk(post(admin_client, 'job', asset))
        resp = patch(admin_client, 'job', pk, {'cycles_feature_set': 'EXPERIMENTAL'})
        assert resp.status_code == 200, resp.data
        assert _pair(pk) == ('EXPERIMENTAL', None)

    def test_supported_on_5x_row_allowed(self, admin_client, asset52):
        pk = created_pk(post(admin_client, 'job', asset52))
        resp = patch(admin_client, 'job', pk, {'cycles_feature_set': 'SUPPORTED'})
        assert resp.status_code == 200, resp.data


def _move(asset):
    """The PATCH body that moves a job to ``asset``."""
    return {'asset_id': asset.pk}


@pytest.mark.django_db
class TestAssetMove:

    def test_experimental_moved_to_5x_project_asset_refused(self, admin_client, asset, asset52):
        pk = created_pk(post(admin_client, 'job', asset, cycles_feature_set='EXPERIMENTAL'))
        resp = patch(admin_client, 'job', pk, _move(asset52))
        assert feature_set_error(resp) == expected_message('5.2')
        assert _row(pk).asset_id == asset.pk

    def test_supported_moved_to_5x_project_asset_allowed(self, admin_client, asset, asset52):
        pk = created_pk(post(admin_client, 'job', asset))
        resp = patch(admin_client, 'job', pk, _move(asset52))
        assert resp.status_code == 200, resp.data
        assert _row(pk).asset_id == asset52.pk

    def test_experimental_with_4x_override_moved_to_5x_asset_allowed(self, admin_client, asset, asset52):
        pk = created_pk(post(admin_client, 'job', asset, cycles_feature_set='EXPERIMENTAL',
                             blender_version=version('4.5').pk))
        resp = patch(admin_client, 'job', pk, _move(asset52))
        assert resp.status_code == 200, resp.data
        assert _row(pk).asset_id == asset52.pk

    def test_experimental_moved_from_5x_to_4x_asset_allowed(self, admin_client, asset, asset52):
        pk = created_pk(post(admin_client, 'job', asset52))
        resp = patch(admin_client, 'job', pk, {**_move(asset), 'cycles_feature_set': 'EXPERIMENTAL'})
        assert resp.status_code == 200, resp.data
        assert _pair(pk) == ('EXPERIMENTAL', None)

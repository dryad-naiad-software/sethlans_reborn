# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#643: the built names of tile and frame jobs fit ``Job.name``; a typed name stays within 40 characters.

SQLite does not enforce a column's length, so the lengths are compared with the field's ``max_length``.
"""

import pytest

from workers.constants import RenderSettings, TilingConfiguration
from workers.models import Animation, Job, TiledJob

JOBS_URL = '/api/jobs/'
ANIMATIONS_URL = '/api/animations/'
TILED_URL = '/api/tiled-jobs/'
PARENT = 'P' * 40
# The highest frame number every supported database holds in an integer column.
LAST_FRAME = 2_147_483_647
TOO_LONG = {'name': ['Ensure this field has no more than 40 characters.']}
RESOLUTION = {RenderSettings.RESOLUTION_X: 100, RenderSettings.RESOLUTION_Y: 100}
GRID_2X2 = [f'_Tile_{y}_{x}' for y in range(2) for x in range(2)]


def _body(kind, name, project, asset):
    """The create request of one of the four kinds of work."""
    body = {'name': name, 'asset_id': asset.pk}
    if kind == 'job':
        return JOBS_URL, {**body, 'output_file_pattern': '//render/f_####.png'}
    body['project'] = str(project.pk)
    if kind == 'tiled_job':
        return TILED_URL, {**body, 'final_resolution_x': 100, 'final_resolution_y': 100,
                           'tile_count_x': 2, 'tile_count_y': 2}
    body.update(output_file_pattern='//render/f_####.png', start_frame=LAST_FRAME, end_frame=LAST_FRAME)
    if kind == 'tiled_animation':
        body.update(tiling_config=TilingConfiguration.TILE_2X2, render_settings=RESOLUTION)
    return ANIMATIONS_URL, body


def _create(client, kind, name, project, asset):
    url, body = _body(kind, name, project, asset)
    return client.post(url, data=body, format='json')


@pytest.mark.django_db
@pytest.mark.parametrize('kind, suffixes', [
    ('tiled_job', GRID_2X2),
    ('animation', [f'_Frame_{LAST_FRAME}']),
    ('tiled_animation', [f'_Frame_{LAST_FRAME}{tile}' for tile in GRID_2X2]),
])
def test_child_jobs_of_a_40_character_parent_keep_their_full_names(admin_client, project, asset, kind, suffixes):
    """#643: the column was 40 characters, so PostgreSQL and MySQL refused these names."""
    resp = _create(admin_client, kind, PARENT, project, asset)

    assert resp.status_code == 201, resp.data
    names = list(Job.objects.values_list('name', flat=True))
    assert sorted(names) == sorted(PARENT + suffix for suffix in suffixes)
    assert max(map(len, names)) <= Job._meta.get_field('name').max_length


@pytest.mark.django_db
@pytest.mark.parametrize('kind', ['job', 'tiled_job', 'animation', 'tiled_animation'])
def test_a_typed_41_character_name_is_refused(admin_client, project, asset, kind):
    """#643: the wider column does not widen what a person may type."""
    resp = _create(admin_client, kind, 'P' * 41, project, asset)

    assert resp.status_code == 400
    assert resp.json() == TOO_LONG
    assert not (Job.objects.exists() or TiledJob.objects.exists() or Animation.objects.exists())


@pytest.mark.django_db
@pytest.mark.parametrize('name, status', [('PPP', 400), (PARENT, 201)])
def test_a_typed_job_name_still_has_4_to_40_characters(admin_client, project, asset, name, status):
    """#643: the serializer states both limits itself now; the column no longer gives them."""
    assert _create(admin_client, 'job', name, project, asset).status_code == status


@pytest.mark.django_db
def test_an_update_may_send_a_childs_long_name_back_but_not_type_one(admin_client, project, asset):
    """#643: an admin write of a child job does not fail on the job's own name."""
    assert _create(admin_client, 'animation', PARENT, project, asset).status_code == 201
    job = Job.objects.get()
    url = f'{JOBS_URL}{job.pk}/'
    body = {'name': job.name, 'asset_id': asset.pk, 'output_file_pattern': job.output_file_pattern}

    kept = admin_client.patch(url, data=body, format='json')
    renamed = admin_client.patch(url, data={**body, 'name': 'Q' * 41}, format='json')

    assert kept.status_code == 200, kept.data
    assert renamed.status_code == 400
    assert renamed.json() == TOO_LONG
    assert Job.objects.get().name == job.name

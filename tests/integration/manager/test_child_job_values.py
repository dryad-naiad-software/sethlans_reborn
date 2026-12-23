# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#655: a frame or tile job keeps the values it copied from its animation or tiled job.
"""
import pytest

from workers.models import Job
from workers.serializers import JobSerializer

from .cycles_feature_set_helpers import job_payload, version
from .priority_helpers import ANIMATIONS, JOBS, TILED_JOBS, animation_body, tiled_body
from .scene_helpers import scene_asset

pytestmark = pytest.mark.django_db

MESSAGE = 'This job belongs to an animation or tiled job; its values cannot be changed.'
#: Writable fields that were not copied from a parent: an update may send them.
CHANGEABLE = {
    'name',  # a tile's name has its own rule (#644)
    'engine_build', 'status', 'started_at', 'completed_at', 'last_output', 'error_message',
    'render_time_seconds', 'priority',
}
TILED_ANIMATION = {
    'tiling_config': '2x2', 'render_settings': {'render.resolution_x': 100, 'render.resolution_y': 100},
}
CHILDREN = {
    'frame': (ANIMATIONS, animation_body, {}),
    'animation tile': (ANIMATIONS, animation_body, TILED_ANIMATION),
    'tile': (TILED_JOBS, tiled_body, {}),
}


def _child(client, kind, project, asset):
    url, body, extra = CHILDREN[kind]
    resp = client.post(url, body(project, asset, **extra), format='json')
    assert resp.status_code == 201, resp.data
    return Job.objects.earliest('pk')


def _stored(job):
    return Job.objects.filter(pk=job.pk).values().get()


def test_every_writable_job_field_is_fixed_on_a_child_or_named_as_changeable():
    """#655: a new writable field must be declared one or the other."""
    writable = {name for name, field in JobSerializer().fields.items() if not field.read_only}
    assert writable - CHANGEABLE == set(JobSerializer.fixed_after_creation)


@pytest.mark.parametrize('kind', list(CHILDREN))
def test_other_values_are_refused(admin_client, project, asset, kind):
    """#655: 400 with one sentence under each field's key; the job is untouched."""
    job = _child(admin_client, kind, project, asset)
    before = _stored(job)
    sent = {
        'asset_id': scene_asset(project, 'Other655').pk, 'start_frame': 7, 'end_frame': 7,
        'output_file_pattern': '//render/other_####.png', 'render_settings': {'cycles.samples': 8},
        'blender_version': version('4.5').pk, 'render_engine': 'BLENDER_EEVEE_NEXT', 'render_device': 'CPU',
        'cycles_feature_set': 'SUPPORTED',
    }
    resp = admin_client.patch(f'{JOBS}{job.pk}/', sent, format='json')
    assert (resp.status_code, resp.data) == (400, {field: [MESSAGE] for field in JobSerializer.fixed_after_creation})
    assert _stored(job) == before


@pytest.mark.parametrize('kind', list(CHILDREN))
def test_the_full_representation_sent_back_is_accepted(admin_client, project, asset, kind):
    """#655: unchanged values are no change; a tile's pattern made on Windows would not pass the create rules."""
    job = _child(admin_client, kind, project, asset)
    before = _stored(job)
    body = admin_client.get(f'{JOBS}{job.pk}/').data
    body = {**body, 'asset_id': body['asset']['id']}
    del body['status']  # no job may be sent its own status (the transition rule)
    resp = admin_client.put(f'{JOBS}{job.pk}/', body, format='json')
    assert resp.status_code == 200, resp.data
    assert _stored(job) == before


def test_an_ordinary_job_stays_editable(admin_client, asset):
    """#655: the rule is for child jobs only."""
    pk = admin_client.post(JOBS, job_payload(asset), format='json').data['id']
    sent = {'start_frame': 3, 'end_frame': 3, 'output_file_pattern': '//render/b_####.png',
            'render_settings': {'cycles.samples': 8}}
    resp = admin_client.patch(f'{JOBS}{pk}/', sent, format='json')
    assert resp.status_code == 200, resp.data
    assert {key: resp.data[key] for key in sent} == sent

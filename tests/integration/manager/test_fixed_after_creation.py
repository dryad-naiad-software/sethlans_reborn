# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#646: the values the child jobs were made from cannot be changed by an update.
"""
import pytest

from workers.models import Animation, Job, Project, TiledJob
from workers.serializers import AnimationSerializer, TiledJobSerializer

from .cycles_feature_set_helpers import job_payload, version
from .priority_helpers import ANIMATIONS, JOBS, TILED_JOBS, animation_body, tiled_body
from .scene_helpers import scene_asset

pytestmark = pytest.mark.django_db

KINDS = {
    'animation': (ANIMATIONS, animation_body, AnimationSerializer, Animation, 'animation'),
    'tiled job': (TILED_JOBS, tiled_body, TiledJobSerializer, TiledJob, 'tiled job'),
}
#: Writable fields an update may still send: ``priority`` is ignored (PR-2) and
#: ``video_settings`` has its own refusal (VO-VID-3).
CHANGEABLE = {'name', 'priority', 'video_settings'}

#: Another value for every fixed field (``project`` and ``asset_id`` need rows).
OTHER = {
    'project': lambda: str(Project.objects.create(name='Other646', blender_version=version('4.5')).pk),
    'asset_id': lambda: scene_asset(Project.objects.get(name='IntegrationProject'), 'Other646').pk,
    'output_file_pattern': lambda: '//render/other/frame_####.png',
    'start_frame': lambda: 2,
    'end_frame': lambda: 9,
    'frame_step': lambda: 2,
    'final_resolution_x': lambda: 800,
    'final_resolution_y': lambda: 600,
    'tile_count_x': lambda: 3,
    'tile_count_y': lambda: 3,
    'blender_version': lambda: version('4.5').pk,
    'render_engine': lambda: 'BLENDER_EEVEE_NEXT',
    'render_device': lambda: 'CPU',
    'cycles_feature_set': lambda: 'SUPPORTED',
    'render_settings': lambda: {'cycles.samples': 8},
    'tiling_config': lambda: '2x2',
}


def _made(client, kind, project, asset, **extra):
    url, body = KINDS[kind][:2]
    resp = client.post(url, body(project, asset, **extra), format='json')
    assert resp.status_code == 201, resp.data
    return f"{url}{resp.data['id']}/"


def _jobs():
    return list(Job.objects.order_by('pk').values())


@pytest.mark.parametrize('kind', list(KINDS))
def test_every_writable_field_is_fixed_or_named_as_changeable(kind):
    """#646: a new writable field must be declared one or the other."""
    serializer = KINDS[kind][2]
    writable = {name for name, field in serializer().fields.items() if not field.read_only}
    assert writable - CHANGEABLE == set(serializer.fixed_after_creation)


@pytest.mark.parametrize('kind', list(KINDS))
def test_other_values_are_refused(admin_client, project, asset, kind):
    """#646: 400 with one sentence under each field's key; parent and jobs are untouched."""
    url = _made(admin_client, kind, project, asset)
    _, _, serializer, model, noun = KINDS[kind]
    before = (list(model.objects.values()), _jobs())
    sent = {field: OTHER[field]() for field in serializer.fixed_after_creation}
    resp = admin_client.patch(url, sent, format='json')
    message = f'This cannot be changed after the jobs were made; create a new {noun}.'
    assert (resp.status_code, resp.data) == (400, {field: [message] for field in sent})
    assert (list(model.objects.values()), _jobs()) == before


@pytest.mark.parametrize('kind, extra', [
    ('animation', {'tiling_config': '2x2',
                   'render_settings': {'render.resolution_x': 100, 'render.resolution_y': 100}}),
    ('tiled job', {'render_settings': {'cycles.samples': 8}}),
], ids=list(KINDS))
def test_the_full_representation_sent_back_renames(admin_client, project, asset, kind, extra):
    """#646: unchanged values are accepted, the name still changes and the jobs are left alone."""
    url = _made(admin_client, kind, project, asset, blender_version=version('4.5').pk, **extra)
    body = admin_client.get(url).data
    body = {**body, 'asset_id': body['asset']['id'], 'name': 'Renamed646'}
    before = _jobs()
    resp = admin_client.put(url, body, format='json')
    assert (resp.status_code, resp.data.get('name')) == (200, 'Renamed646'), resp.data
    assert _jobs() == before


@pytest.mark.parametrize('kind', list(KINDS))
def test_an_unchanged_value_is_accepted_when_a_new_row_could_not_have_it(admin_client, project, asset, kind):
    """#646: the create rules are not run again; here the project moved to Blender 5.2 afterwards (#244)."""
    Project.objects.filter(pk=project.pk).update(blender_version=version('4.5'))
    url = _made(admin_client, kind, project, asset, cycles_feature_set='EXPERIMENTAL')
    Project.objects.filter(pk=project.pk).update(blender_version=version('5.2'))
    resp = admin_client.patch(url, {'cycles_feature_set': 'EXPERIMENTAL'}, format='json')
    assert resp.status_code == 200, resp.data


@pytest.mark.parametrize('kind', list(KINDS))
def test_the_name_alone_can_be_changed(admin_client, project, asset, kind):
    """#646: a PATCH of the name runs none of the create rules on the missing values."""
    resp = admin_client.patch(_made(admin_client, kind, project, asset), {'name': 'Renamed646'}, format='json')
    assert (resp.status_code, resp.data.get('name')) == (200, 'Renamed646'), resp.data


def test_a_sent_animation_is_ignored_on_create_and_update(admin_client, project, asset):
    """#646: ``animation`` is read-only, so no job is made into an animation or moved between two."""
    _made(admin_client, 'animation', project, asset, priority=2)
    _made(admin_client, 'animation', project, asset, name='Second646')
    frame = Job.objects.earliest('pk')
    other = Animation.objects.get(name='Second646').pk

    made = admin_client.post(JOBS, job_payload(asset, animation=other), format='json')
    assert (made.status_code, made.data.get('animation'), made.data.get('priority')) == (201, None, 1), made.data
    assert Job.objects.get(pk=made.data['id']).animation_id is None
    for pk, own, sent in ((frame.pk, frame.animation_id, other), (frame.pk, frame.animation_id, None),
                          (made.data['id'], None, other)):
        resp = admin_client.patch(f'{JOBS}{pk}/', {'animation': sent}, format='json')
        assert resp.status_code == 200, resp.data
        assert Job.objects.get(pk=pk).animation_id == own


@pytest.mark.parametrize('kind', list(KINDS))
def test_an_equal_value_of_another_type_is_not_stored(admin_client, project, asset, kind):
    """#646: 100.0 equals 100, but a tiled image with a stored 100.0 cannot be assembled."""
    url = _made(admin_client, kind, project, asset, render_settings={'render.resolution_percentage': 100})
    body = {'render_settings': {'render.resolution_percentage': 100.0}}
    resp = admin_client.patch(url, body, format='json')
    assert resp.status_code == 200, resp.data
    stored = KINDS[kind][3].objects.get().render_settings['render.resolution_percentage']
    assert (stored, type(stored)) == (100, int)

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-DO-1 and UR-OW-2: what a person does with their own projects, and what stays with admins."""
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from workers.models import Animation, Asset, Job, Project, TiledJob
from workers.models.animation_videos import AnimationVideo

from tests.integration.manager.scene_helpers import SCENES
from tests.integration.manager.sequence.submission_helpers import ffmpeg_ready


pytestmark = pytest.mark.django_db

JOB = {'name': 'NewJob', 'output_file_pattern': '//o/f_####.png', 'start_frame': 1, 'end_frame': 1}
TILED = {'name': 'NewTiled', 'final_resolution_x': 640, 'final_resolution_y': 480, 'tile_count_x': 2,
         'tile_count_y': 2}
ANIMATION = {'name': 'NewAnimation', 'output_file_pattern': '//o/f_####.png', 'start_frame': 1, 'end_frame': 2,
             'frame_step': 1}
VIDEO_SETTINGS = {'preset': 'web_h264', 'framerate': 24}


def _post(world, url, body=None, **extra):
    return world.ann.post(url, body, format='json', **extra)


def _own_url(template, rows):
    return template.format(job=rows.job.pk, project=rows.project.pk, asset=rows.asset.pk, animation=rows.animation.pk,
                           tiled=rows.tiled.pk, video=rows.video.pk)


# (what, method, url, body or a function of the rows, expected status)
OWN_WORK = [
    ('rename a project', 'patch', '/api/projects/{project}/', {'name': 'Renamed'}, 200),
    ('pause a project', 'post', '/api/projects/{project}/pause/', None, 200),
    ('cancel its jobs', 'post', '/api/projects/{project}/cancel_all_jobs/', None, 200),
    ('read a scene again', 'post', '/api/assets/{asset}/read-scene/', None, 409),
    ('choose a blend', 'post', '/api/assets/{asset}/choose-blend/', {'blend_path': 'x.blend'}, 400),
    ('read a job', 'get', '/api/jobs/{job}/', None, 200),
    ('pause a job', 'post', '/api/jobs/{job}/pause/', None, 200),
    ('cancel a job', 'post', '/api/jobs/{job}/cancel/', None, 200),
    ('requeue a queued job', 'post', '/api/jobs/{job}/requeue/', None, 409),
    ('delete a job', 'delete', '/api/jobs/{job}/', None, 204),
    ('pause a tiled job', 'post', '/api/tiled-jobs/{tiled}/pause/', None, 200),
    ('unpause a tiled job', 'post', '/api/tiled-jobs/{tiled}/unpause/', None, 200),
    # This fixture's tiled job has no tile rows, which a requeue cannot repair (#642): 409 shows she reached it.
    ('requeue a tiled job', 'post', '/api/tiled-jobs/{tiled}/requeue/', None, 409),
    ('delete a tiled job', 'delete', '/api/tiled-jobs/{tiled}/', None, 204),
    ('pause an animation', 'post', '/api/animations/{animation}/pause/', None, 200),
    ('unpause an animation', 'post', '/api/animations/{animation}/unpause/', None, 200),
    ('requeue an animation', 'post', '/api/animations/{animation}/requeue/', None, 200),
    ('download frames', 'get', '/api/animations/{animation}/download/', None, 404),
    ('read a video', 'get', '/api/animation-videos/{video}/', None, 200),
    ('download a video', 'get', '/api/animation-videos/{video}/download/', None, 404),
    ('delete a video', 'delete', '/api/animation-videos/{video}/', None, 204),
    ('delete an animation', 'delete', '/api/animations/{animation}/', None, 204),
    ('delete a scene', 'delete', '/api/assets/{asset}/', None, 204),
    ('delete a project', 'delete', '/api/projects/{project}/', None, 204),
]


@pytest.mark.parametrize('what, method, url, body, expected', OWN_WORK, ids=[row[0] for row in OWN_WORK])
def test_a_person_works_with_their_own_rows(world, what, method, url, body, expected):
    """UR-DO-1: each action on Ann's own row is open to Ann."""
    response = getattr(world.ann, method)(_own_url(url, world.ann_rows), body, format='json')
    assert response.status_code == expected, response.content


def test_a_person_unpauses_their_project_and_job(world):
    """UR-DO-1: pause then unpause, on a project and on a job."""
    rows = world.ann_rows
    for kind, row in (('projects', rows.project), ('jobs', rows.job)):
        assert world.ann.post(f'/api/{kind}/{row.pk}/pause/').status_code == 200
        assert world.ann.post(f'/api/{kind}/{row.pk}/unpause/').status_code == 200


def test_a_person_creates_and_requeues_a_canceled_job(world):
    """UR-DO-1: create a job, cancel it, requeue it."""
    asset = world.ann_rows.asset
    created = _post(world, '/api/jobs/', {**JOB, 'asset_id': asset.pk})
    assert created.status_code == 201, created.content
    job = created.json()['id']
    assert world.ann.post(f'/api/jobs/{job}/cancel/').status_code == 200
    assert world.ann.post(f'/api/jobs/{job}/requeue/').status_code == 200
    assert Job.objects.get(pk=job).status == 'QUEUED'


def test_a_person_creates_projects_scenes_tiled_jobs_and_animations(world):
    """UR-DO-1: create a project, upload a scene, then a tiled job and an animation from it."""
    project = _post(world, '/api/projects/', {'name': 'Fresh'})
    assert project.status_code == 201, project.content
    assert Project.objects.get(pk=project.json()['id']).owner == world.users['ann']
    # a real scene, so the real read runs and finds no outside files (UR-SC-3); a stub would be a failed read
    blend = SimpleUploadedFile('s.blend', (SCENES / 's45.blend').read_bytes(), content_type='application/octet-stream')
    scene = world.ann.post('/api/assets/', {'name': 'FreshScene', 'project': project.json()['id'],
                                            'blend_file': blend}, format='multipart')
    assert scene.status_code == 201, scene.content
    own = {'project': project.json()['id'], 'asset_id': scene.json()['id']}
    assert _post(world, '/api/tiled-jobs/', {**TILED, **own}).status_code == 201
    assert _post(world, '/api/animations/', {**ANIMATION, **own}).status_code == 201
    assert (Asset.objects.filter(project=own['project']).count(), TiledJob.objects.filter(project=own['project']).count(),
            Animation.objects.filter(project=own['project']).count()) == (1, 1, 1)


def test_a_person_makes_and_retries_a_video(world, mocker):
    """UR-DO-1: make another video of a DONE animation, retry an ERROR one."""
    mocker.patch('workers.video_assembler.start_build')
    animation = world.ann_rows.animation
    with ffmpeg_ready():
        made = _post(world, '/api/animation-videos/', {'animation': animation.pk, 'video_settings': VIDEO_SETTINGS})
        assert made.status_code == 201, made.content
        AnimationVideo.objects.filter(pk=made.json()['id']).update(status='ERROR')
        retried = world.ann.post(f"/api/animation-videos/{made.json()['id']}/retry/")
    assert retried.status_code == 200, retried.content


@pytest.mark.parametrize('method', ['put', 'patch'])
def test_a_person_does_not_edit_their_own_job(world, method):
    """UR-DO-1: PUT and PATCH on jobs stay admin-only (the route-table test covers the rest of what stays admin-only)."""
    url = f'/api/jobs/{world.ann_rows.job.pk}/'
    response = getattr(world.ann, method)(url, {'name': 'Edited'}, format='json')
    assert response.status_code == 403, response.content
    assert Job.objects.get(pk=world.ann_rows.job.pk).name == 'AnnJob'


def test_a_persons_job_create_takes_only_what_they_set(world):
    """UR-DO-1: status, result and time fields and ``animation`` are 400 on a person's job create."""
    extra = {'status': 'DONE', 'animation': 1, 'completed_at': '2026-01-01T00:00:00Z', 'started_at': 'x',
             'render_time_seconds': 3.0, 'last_output': 'x', 'error_message': 'x', 'assigned_worker': 1,
             'tiled_job': 'x', 'output_file': 'x'}
    count = Job.objects.count()
    response = _post(world, '/api/jobs/', {**JOB, 'asset_id': world.ann_rows.asset.pk, **extra})
    assert response.status_code == 400, response.content
    assert response.json() == {'detail': f"Unknown keys: {', '.join(sorted(extra))}."}
    assert Job.objects.count() == count


def test_a_persons_job_create_takes_priority_and_render_settings(world):
    """UR-DO-1: the name, scene, priority and render settings are accepted."""
    body = {**JOB, 'asset_id': world.ann_rows.asset.pk, 'priority': 0, 'render_engine': 'CYCLES',
            'render_settings': {'render.resolution_x': 640}}
    response = _post(world, '/api/jobs/', body)
    assert response.status_code == 201, response.content
    assert response.json()['priority'] == 0


def test_an_admin_still_sets_any_job_field(world):
    """UR-DO-1: the key list is a person's; an admin's create is as before."""
    response = world.admin.post('/api/jobs/', {**JOB, 'asset_id': world.ann_rows.asset.pk, 'status': 'QUEUED'},
                                format='json')
    assert response.status_code == 201, response.content

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Not a test module. Two users, an admin and a worker, each user with a project and one of every owned row (UR-OW).
"""
from types import SimpleNamespace

import pytest

from tests.integration.manager.animation_video_helpers import make_animation, make_video
from tests.integration.manager.machine_test_helpers import pair_record
from tests.integration.manager.sequence.submission_helpers import (
    done_discovery, measure_submission, pieces_of, submit,
)
from tests.integration.manager.unreal_helpers import unreal_asset
from tests.integration.manager.unreal_pilot_helpers import ready_worker
from tests.integration.manager.scene_helpers import scene_asset
from workers.models import (
    Animation, AnimationFrame, AnimationVideo, Asset, Job, JobFailure, Project, SequenceShot, TiledJob,
)

from .helpers import make_project, make_user, sign_in

ANN_PROJECT = 'AnnProject'
CHECKED_INFO = {'outside_files': [], 'outside_unchecked': 0}
NAME, HOSTNAME, CARD = 'Secretname-Seven', 'secrethost-seven', 'Secret Graphics 9000'
OWNED_MODELS = (Project, Asset, Job, TiledJob, Animation, AnimationFrame, AnimationVideo)


def owned_rows(owner, tag):
    """A project of ``owner`` with a scene, a job, a tiled job, an animation and an ERROR video."""
    project = make_project(owner, f'{tag}Project')
    asset = scene_asset(project, f'{tag}Scene', info=CHECKED_INFO)  # a checked read with no outside files (UR-SC-3)
    animation = make_animation(project, asset)
    return SimpleNamespace(
        project=project, asset=asset, animation=animation,
        job=Job.objects.create(name=f'{tag}Job', asset=asset, output_file_pattern='//out/f_####.png',
                               start_frame=1, end_frame=1),
        tiled=TiledJob.objects.create(
            name=f'{tag}Tiled', project=project, asset=asset, final_resolution_x=640, final_resolution_y=480,
            tile_count_x=2, tile_count_y=2),
        video=make_video(animation, 'ERROR'),
    )


@pytest.fixture
def world(scene_roots, default_version):
    """Ann and Bob (users), a boss (admin), and the rows of Ann and of Bob; ``ann`` and ``bob`` are signed in."""
    users = {name: make_user(name) for name in ('ann', 'bob')}
    boss = make_user('boss', staff=True)
    return SimpleNamespace(
        users=users, boss=boss, ann=sign_in(users['ann']), bob=sign_in(users['bob']), admin=sign_in(boss),
        ann_rows=owned_rows(users['ann'], 'Ann'), bob_rows=owned_rows(users['bob'], 'Bob'),
    )


def snapshot():
    """Every row of every owned model, to compare before and after a refused call."""
    return {model.__name__: list(model.objects.order_by('pk').values()) for model in OWNED_MODELS}


@pytest.fixture
def unreal_scene(world, settings, tmp_path, worker_with_token):
    """Ann owns a Blender job that failed on the machine, an Unreal version with shots, pieces and its machine rows."""
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    worker, client = worker_with_token
    worker.name, worker.hostname, worker.gpu_name = NAME, HOSTNAME, CARD
    worker.save(update_fields=['name', 'hostname', 'gpu_name'])
    asset = unreal_asset()
    Project.objects.filter(pk=asset.project_id).update(owner=world.users['ann'])
    done_discovery(world.admin, asset, worker, client)
    ready_worker(worker)
    submission, _ = submit(world.admin, asset, sound=False)
    measure_submission(asset, worker=worker, submission=submission)
    pair_record(asset, submission.piece_target_sha256, worker, verdict='does_not_fit', gpu_name=CARD)
    piece = pieces_of(submission)[0]
    SequenceShot.objects.filter(submission=submission).update(timings=[
        {'job': piece.pk, 'worker': HOSTNAME, 'gpu_name': CARD, 'card_key': 'k', 'at': '2026-01-01T00:00:00Z'}])
    blender = world.ann_rows.job
    Job.objects.filter(pk=blender.pk).update(assigned_worker=worker, last_output=f'rendered on {HOSTNAME} / {CARD}')
    JobFailure.objects.create(job=blender, worker=worker, worker_name=NAME, kind='machine', error='boom')
    piece.render_settings['unreal.card_kind'] = '10de:2b85:00a1'
    Job.objects.filter(pk=piece.pk).update(render_settings=piece.render_settings, assigned_worker=worker,
                                           last_output=HOSTNAME)
    return world, submission, piece, blender

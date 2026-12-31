# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-OW-2: the owner changes between the scoped read and the row lock; the answer is a 404 and nothing is written."""
import pytest

from workers.models import Project
from workers.views.animations import AnimationViewSet
from workers.views.jobs import JobViewSet
from workers.views.projects import ProjectViewSet
from workers.views.tiled_jobs import TiledJobViewSet

from .scope_helpers import snapshot

pytestmark = pytest.mark.django_db

CASES = [
    (JobViewSet, 'jobs', 'job', 'cancel'), (JobViewSet, 'jobs', 'job', 'requeue'),
    (JobViewSet, 'jobs', 'job', 'pause'), (JobViewSet, 'jobs', 'job', 'unpause'),
    (ProjectViewSet, 'projects', 'project', 'cancel_all_jobs'),
    (JobViewSet, 'jobs', 'job', 'priority'), (AnimationViewSet, 'animations', 'animation', 'priority'),
    (TiledJobViewSet, 'tiled-jobs', 'tiled', 'priority'),
    (AnimationViewSet, 'animations', 'animation', 'cancel'), (TiledJobViewSet, 'tiled-jobs', 'tiled', 'cancel'),
]


@pytest.mark.parametrize('viewset, family, kind, action', CASES, ids=[case[3] for case in CASES])
def test_a_row_that_changed_owner_before_its_lock_is_a_missing_row(world, mocker, viewset, family, kind, action):
    """UR-OW-2: after the lock by the scoped pk, a plain read of the scope decides; the lock is never taken through it."""
    seen = {}
    original = viewset.get_object

    def moving(self):
        row = original(self)
        Project.objects.filter(pk=world.ann_rows.project.pk).update(owner=world.users['bob'])
        seen['after the move'] = snapshot()
        return row

    mocker.patch.object(viewset, 'get_object', moving)
    row = getattr(world.ann_rows, kind)
    response = world.ann.post(f'/api/{family}/{row.pk}/{action}/', {'priority': 0} if action == 'priority' else None,
                              format='json')
    assert response.status_code == 404, response.content
    assert snapshot() == seen['after the move']


def test_a_video_create_rechecks_the_scope_after_the_animation_lock(world, mocker):
    """UR-OW-2: the owner moves after the first scope check of a video create; 404 and no video row."""
    from workers.models import AnimationVideo
    from workers.parent_status import lock_parent
    from workers.services import animation_video_writes as writes
    animation = world.ann_rows.animation
    count = AnimationVideo.objects.count()

    def moving(model, pk):
        row = lock_parent(model, pk)
        Project.objects.filter(pk=world.ann_rows.project.pk).update(owner=world.users['bob'])
        return row

    mocker.patch.object(writes, 'lock_parent', moving)
    response = world.ann.post('/api/animation-videos/', {'animation': animation.pk, 'video_settings': {}},
                              format='json')
    assert response.status_code == 404, response.content
    assert AnimationVideo.objects.count() == count

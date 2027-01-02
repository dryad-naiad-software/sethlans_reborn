# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#948: after an older copy of the database is put back, new sequence versions
and animation videos get ids that were used before.  They never take an id
whose folder is still on the disk, so the files of the lost rows stay.
"""
import os
from uuid import uuid4

import pytest
from django.db import connection
from django.db.models.signals import post_delete, post_save, pre_delete, pre_save
from django.test.utils import CaptureQueriesContext

from workers.models import AnimationVideo, Job, SequenceShot, SequenceSubmission
from workers.models.upload_paths import animation_video_name, animation_videos_dir
from workers.models.upload_paths_sequence import project_dir, submission_dir
from workers.services.unused_ids import names_in
from workers.video_build_files import move_into_media

from .animation_video_helpers import ANIMATIONS, NTSC, VIDEOS, make_animation, make_video, payload, video_of
from .sequence.submission_helpers import SUBMISSIONS, done_discovery, ffmpeg_ready, submit
from .unreal_helpers import unreal_asset

pytestmark = pytest.mark.django_db


@pytest.fixture
def media(settings, tmp_path):
    root = tmp_path / 'media'
    root.mkdir()
    settings.MEDIA_ROOT = str(root)
    return root


@pytest.fixture
def unreal(admin_client, media, worker_with_token):
    """An Unreal project whose shots are read, so that a new version is planned at once."""
    asset = unreal_asset()
    done_discovery(admin_client, asset, *worker_with_token)
    return asset


@pytest.fixture
def start(mocker):
    return mocker.patch('workers.video_assembler.start_build')


def _lost_file(media, folder, name='video.mp4'):
    path = media / folder / name
    path.parent.mkdir(parents=True)
    path.write_bytes(b'lost')
    return path


def _lost_versions(admin_client, asset, media, count):
    """Files of ``count`` versions the database does not know, for the ids it gives next; the last id it gave."""
    last, _ = submit(admin_client, asset, sound=False)
    return last.pk, [_lost_file(media, submission_dir(asset.project_id, last.pk + number), 'whole/video.mp4')
                     for number in range(1, count + 1)]


def _all_there(paths):
    return all(path.read_bytes() == b'lost' for path in paths)


def test_a_new_version_passes_the_ids_of_lost_ones(admin_client, unreal, media, django_capture_on_commit_callbacks):
    """#948: three taken ids in a row: the next version gets the fourth, is planned once, and nothing is left of
    the rows that were given up; deleting it leaves the files of the lost versions."""
    last, lost = _lost_versions(admin_client, unreal, media, 3)
    jobs, shots = Job.objects.count(), SequenceShot.objects.count()

    submission, _ = submit(admin_client, unreal, sound=False)

    assert submission.pk == last + 4 and submission.version == 2
    assert list(SequenceSubmission.objects.order_by('pk').values_list('pk', flat=True)) == [last, submission.pk]
    made = Job.objects.filter(sequence_submission=submission).count()
    assert made and Job.objects.count() == jobs + made
    assert SequenceShot.objects.count() == shots + SequenceShot.objects.filter(submission=submission).count()
    own = _lost_file(media, submission_dir(unreal.project_id, submission.pk), 'whole/video.mp4')
    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(f'{SUBMISSIONS}{submission.pk}/').status_code == 204
    assert not own.exists() and _all_there(lost)


def test_hundreds_of_lost_versions_cost_few_queries_each(admin_client, unreal, media):
    """#948: each id that is given up costs the same few queries, and the version after it none."""
    last, lost = _lost_versions(admin_client, unreal, media, 300)
    with CaptureQueriesContext(connection) as many:
        submission, _ = submit(admin_client, unreal, sound=False)
    assert submission.pk == last + 301 and _all_there(lost)
    with CaptureQueriesContext(connection) as plain:
        submit(admin_client, unreal, sound=False)
    assert len(many) - len(plain) <= 300 * 8


def test_another_video_passes_the_id_of_a_lost_one(
        admin_client, project, asset, media, start, django_capture_on_commit_callbacks):
    """#948: another video of an animation the copy knows; the lost video stays after the build and the delete,
    and only the video that is kept is built."""
    animation = make_animation(project, asset)
    known = make_video(animation, 'DONE')
    lost = media / animation_video_name(animation, known.pk + 1, 'mp4')
    _lost_file(media, f'{animation_videos_dir(animation)}/{known.pk + 1}', lost.name)
    with ffmpeg_ready(), django_capture_on_commit_callbacks(execute=True):
        response = admin_client.post(VIDEOS, {'animation': animation.pk, 'video_settings': NTSC}, format='json')
    assert response.status_code == 201 and response.data['id'] == known.pk + 2
    start.assert_called_once_with(known.pk + 2)
    assert AnimationVideo.objects.count() == 2

    built = _lost_file(media, '.video-build/one', 'out.mp4')
    name = animation_video_name(animation, known.pk + 2, 'mp4')
    move_into_media(str(built), name)
    AnimationVideo.objects.filter(pk=known.pk + 2).update(status='DONE', file=name)
    with django_capture_on_commit_callbacks(execute=True):
        assert admin_client.delete(f'{VIDEOS}{known.pk + 2}/').status_code == 204
    assert not (media / name).exists() and _all_there([lost])


def test_the_first_video_of_an_animation_passes_the_id_of_a_lost_one(admin_client, project, asset, media):
    """#948: an animation made again gets the id and name of a lost one, and so the folder of its video."""
    before = make_animation(project, asset)
    video = make_video(before, 'DONE')
    lost_id = before.pk + 1
    before.name, before.pk = 'RateAnim', lost_id  # as the lost animation was
    lost = _lost_file(media, f'{animation_videos_dir(before)}/{video.pk + 1}')
    with ffmpeg_ready():
        response = admin_client.post(ANIMATIONS, payload(project, asset, video=NTSC), format='json')
    assert response.status_code == 201 and response.data['id'] == lost_id
    assert AnimationVideo.objects.filter(animation=lost_id).count() == 1
    assert video_of(before).pk == video.pk + 2 and _all_there([lost])


@pytest.mark.parametrize('root', ['missing', 'a_file'])
def test_a_media_folder_that_cannot_be_reached_counts_as_empty(settings, tmp_path, root):
    """#948: no id is taken then, as before, and the folder is not made by the check."""
    path = tmp_path / root
    if root == 'a_file':
        path.write_bytes(b'')
    settings.MEDIA_ROOT = str(path / 'media')
    assert names_in(project_dir(uuid4())) == frozenset() and not os.path.lexists(settings.MEDIA_ROOT)


def test_the_version_folders_are_read_before_the_transaction(admin_client, unreal, mocker):
    """#948: a hanging media share must not hold the locks that claims and heartbeats wait for."""
    outside = len(connection.savepoint_ids)  # of the test's own transaction
    depths = []
    mocker.patch('workers.services.sequence_submit.names_in',
                 side_effect=lambda folder: depths.append(len(connection.savepoint_ids)) or frozenset())
    submit(admin_client, unreal, sound=False)
    assert depths == [outside]


@pytest.mark.parametrize('model', [SequenceSubmission, AnimationVideo])
def test_no_signal_receiver_sees_a_row_that_is_given_up(model):
    """#948: these rows are inserted and deleted again, which a receiver would take for real ones."""
    assert not any(signal.has_listeners(model) for signal in (pre_save, post_save, pre_delete, post_delete))

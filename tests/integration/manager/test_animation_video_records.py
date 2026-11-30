# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests of animation videos as records (video-output spec
VO-VID-2, VO-VID-4, the VO-VID lock rule and the chunk 3 build note).

* VO-VID-4: an animation created with ``video_settings`` has one
  ``PENDING`` video; when its last frame turns DONE that video is claimed
  once and one build starts; an animation without video settings starts
  none; the claim locks the Animation row first.
* Concurrency, with the interleavings driven by a fake ffmpeg (no sleeps):
  two builds at once (two animations) each record only their own video; a
  second video of the same animation lands in its own folder and leaves
  the first one alone; a PATCH, and a whole-row ``Animation.save()`` of a
  row read before the record step, during a build change no video row
  (the chunk 3 note: the old PATCH wrote back a stale ``video_file``); a
  create, retry or delete during a build is refused; a create while the
  first video waits ``PENDING`` on a DONE animation claims that orphan
  and answers 409 (review conc 5).
* Animation delete (review B1): Job, frame and Animation rows are locked
  before the collector deletes the videos; refused while one builds.
* VO-VID-2 migration (G8): an animation that had a video keeps its row,
  gets no ``AnimationVideo`` and its file stays on disk, unreferenced.
"""

import os
from unittest import mock

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tests.row_lock_sql import captured_sql

from workers import parent_dispatch
from workers.models import Animation, AnimationVideo, Job
from workers.services import animation_delete, animation_video_writes as writes

from .animation_video_helpers import (
    ANIMATION_LOCK, NTSC, VIDEOS, assemble, created, done_animation, done_frames, video_lock_order, video_of,
)
from .migration_helpers import migrate_to, migrate_to_latest
from .sequence.submission_helpers import ffmpeg_ready

RUN_FFMPEG = 'workers.video_assembler.run_ffmpeg'
OTHER = {'preset': 'web_vp9', 'framerate': 30}


@pytest.fixture
def media(settings, tmp_path):
    root = tmp_path / 'media'
    root.mkdir()
    settings.MEDIA_ROOT = str(root)
    return root


@pytest.fixture
def start(mocker):
    return mocker.patch('workers.video_assembler.start_build')


def _fake_run(then=None):
    """A ``run_ffmpeg`` stand-in writing the output file, then running ``then``."""
    def run(cmd, _subject):
        with open(cmd[-1], 'wb') as handle:
            handle.write(cmd[-1].encode())
        if then:
            then()
        return True, None
    return run


@pytest.mark.django_db
class TestFirstVideoClaim:

    def test_vo_vid_4_the_pending_video_is_claimed_once_when_the_last_frame_is_done(
            self, admin_client, project, asset, start, django_capture_on_commit_callbacks):
        animation = created(admin_client, project, asset, video=NTSC)
        video = video_of(animation)
        assert video.status == 'PENDING'
        with django_capture_on_commit_callbacks(execute=True):
            for job in Job.objects.filter(animation=animation).order_by('start_frame'):
                job.status = 'DONE'
                job.save()
            parent_dispatch._trigger_video_assembly(animation.pk)  # a second DONE refresh
        video.refresh_from_db()
        assert video.status == 'ASSEMBLING'
        start.assert_called_once_with(video.pk)

    def test_vo_vid_4_an_animation_without_video_settings_starts_no_build(
            self, admin_client, project, asset, start, django_capture_on_commit_callbacks):
        animation = created(admin_client, project, asset)
        with django_capture_on_commit_callbacks(execute=True):
            for job in Job.objects.filter(animation=animation):
                job.status = 'DONE'
                job.save()
        animation.refresh_from_db()
        assert animation.status == 'DONE' and not AnimationVideo.objects.exists()
        start.assert_not_called()

    def test_vo_vid_4_the_claim_locks_the_animation_row_first(self, admin_client, project, asset, start):
        animation = created(admin_client, project, asset, video=NTSC)
        done_animation(animation)
        assert video_lock_order(lambda: parent_dispatch._trigger_video_assembly(animation.pk), animation.pk) == 1

    @pytest.mark.parametrize('route', ['create', 'retry'])
    def test_conc_5_an_orphan_pending_video_is_claimed_not_left_blocking(
            self, admin_client, project, asset, start, django_capture_on_commit_callbacks, route):
        """A DONE animation whose claim did not run: the request starts the orphan and answers 409."""
        animation = created(admin_client, project, asset, video=NTSC)
        orphan = video_of(animation)
        done_animation(animation)
        failed = AnimationVideo.objects.create(animation=animation, settings=orphan.settings, status='ERROR')
        with ffmpeg_ready(), django_capture_on_commit_callbacks(execute=True):
            if route == 'create':
                response = admin_client.post(
                    VIDEOS, {'animation': animation.pk, 'video_settings': OTHER}, format='json')
            else:
                response = admin_client.post(f'{VIDEOS}{failed.pk}/retry/')
        assert (response.status_code, response.data) == (409, {'error': writes.BUILDING})
        orphan.refresh_from_db()
        assert orphan.status == 'ASSEMBLING' and AnimationVideo.objects.count() == 2
        start.assert_called_once_with(orphan.pk)


@pytest.mark.django_db
class TestConcurrentBuilds:

    @pytest.fixture
    def first(self, admin_client, project, asset, media):
        animation = created(admin_client, project, asset, video=NTSC)
        done_frames(animation, media, (1, 2, 3))
        done_animation(animation)
        return video_of(animation)

    def test_two_builds_at_once_each_record_only_their_own_video(self, admin_client, project, asset, media, first):
        second_animation = created(admin_client, project, asset, video=OTHER, name='SecondAnim')
        done_frames(second_animation, media, (1, 2, 3))
        second = video_of(second_animation)

        def inner_build():
            with mock.patch(RUN_FFMPEG, _fake_run()):
                assemble(second)
        with mock.patch(RUN_FFMPEG, _fake_run(then=inner_build)):
            assemble(first)
        first.refresh_from_db()
        second.refresh_from_db()
        assert (first.status, second.status) == ('DONE', 'DONE')
        assert first.file.name.endswith(f'/videos/{first.pk}/rateanim.mp4')
        assert second.file.name.endswith(f'/videos/{second.pk}/secondanim.webm')
        assert (media / first.file.name).exists() and (media / second.file.name).exists()

    def test_g2_another_video_of_the_same_animation_leaves_the_first_alone(
            self, admin_client, media, first, start, django_capture_on_commit_callbacks):
        with mock.patch(RUN_FFMPEG, _fake_run()):
            first = assemble(first)
        kept = (media / first.file.name).read_bytes()
        with ffmpeg_ready(), django_capture_on_commit_callbacks(execute=True):
            response = admin_client.post(
                VIDEOS, {'animation': first.animation_id, 'video_settings': OTHER}, format='json')
        assert response.status_code == 201, response.data
        second = AnimationVideo.objects.get(pk=response.data['id'])
        start.assert_called_once_with(second.pk)
        with mock.patch(RUN_FFMPEG, _fake_run()):
            second = assemble(second)
        first.refresh_from_db()
        assert (first.status, (media / first.file.name).read_bytes()) == ('DONE', kept)
        assert second.status == 'DONE' and os.path.dirname(second.file.name) != os.path.dirname(first.file.name)

    def test_build_note_a_patch_and_a_stale_full_save_during_a_build_write_no_video_row(
            self, admin_client, first, media):
        seen = {}

        def during():
            seen['stale'] = Animation.objects.get(pk=first.animation_id)  # read before the record step
            seen['patch'] = admin_client.patch(
                f'/api/animations/{first.animation_id}/', {'name': 'Renamed Anim'}, format='json')
            seen['create'] = admin_client.post(
                VIDEOS, {'animation': first.animation_id, 'video_settings': OTHER}, format='json')
            seen['retry'] = admin_client.post(f'{VIDEOS}{first.pk}/retry/')
            seen['delete'] = admin_client.delete(f'{VIDEOS}{first.pk}/')
        with mock.patch(RUN_FFMPEG, _fake_run(then=during)):
            video = assemble(first)
        seen['stale'].save()  # what the old PATCH did after the record step
        video.refresh_from_db()
        assert seen['patch'].status_code == 200, seen['patch'].data
        assert [(seen[key].status_code, seen[key].data) for key in ('create', 'retry', 'delete')] == [
            (409, {'error': writes.BUILDING}), (400, {'error': writes.NOT_ERROR}),
            (409, {'error': writes.DELETE_BUILDING})]
        assert video.status == 'DONE' and (media / video.file.name).exists()
        assert AnimationVideo.objects.count() == 1


@pytest.mark.django_db
class TestAnimationDelete:
    """Concurrency review B1: the animation delete locks Job, then frame, then Animation rows before
    Django's collector deletes the video rows (the shared order; never video before Animation)."""

    def test_b1_jobs_then_animation_are_locked_before_the_videos_are_deleted(self, admin_client, project, asset):
        animation = created(admin_client, project, asset, video=NTSC)
        AnimationVideo.objects.filter(animation=animation).update(status='DONE')
        with CaptureQueriesContext(connection) as ctx:
            assert video_lock_order(
                lambda: admin_client.delete(f'/api/animations/{animation.pk}/'), animation.pk) == 1
        sql = captured_sql(ctx)
        job_lock = next(i for i, text in enumerate(sql) if text.startswith('UPDATE "workers_job" SET'))
        animation_lock = next(i for i, text in enumerate(sql) if text.startswith(ANIMATION_LOCK))
        frame_lock = next(i for i, text in enumerate(sql) if i > job_lock and '"workers_animationframe"' in text)
        video_delete = next(i for i, text in enumerate(sql) if text.startswith('DELETE FROM "workers_animationvideo"'))
        job_delete = next(i for i, text in enumerate(sql) if text.startswith('DELETE FROM "workers_job"'))
        assert job_lock < frame_lock < animation_lock < min(video_delete, job_delete)
        assert not Animation.objects.filter(pk=animation.pk).exists() and not AnimationVideo.objects.exists()

    def test_b1_refused_while_a_video_is_assembling(self, admin_client, project, asset):
        animation = created(admin_client, project, asset, video=NTSC)
        AnimationVideo.objects.filter(animation=animation).update(status='ASSEMBLING')
        response = admin_client.delete(f'/api/animations/{animation.pk}/')
        assert (response.status_code, response.data) == (409, {'error': animation_delete.VIDEO_BUILDING})
        assert Animation.objects.filter(pk=animation.pk).exists()
        assert Job.objects.filter(animation=animation).count() == 3 and AnimationVideo.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_vo_vid_2_migration_an_existing_video_loses_its_record_and_keeps_its_file(settings, tmp_path):
    """G8: no data copy.  The file is left for the start sweep (Known limits)."""
    settings.MEDIA_ROOT = str(tmp_path)
    old_file = tmp_path / 'assets' / 'abcd1234' / 'outputs' / 'old-1' / 'video' / 'old.mp4'
    old_file.parent.mkdir(parents=True)
    old_file.write_bytes(b'old video')
    try:
        apps = migrate_to([('workers', '0036_managersettings_enrollment_key_notice_dismissed')])
        version = apps.get_model('workers', 'SupportedBlenderVersion').objects.create(
            major=5, minor=2, series='5.2', resolved_version='5.2.2', is_default=True)
        project = apps.get_model('workers', 'Project').objects.create(name='OldProject', blender_version=version)
        asset = apps.get_model('workers', 'Asset').objects.create(
            name='OldAsset', project=project, blend_file='assets/abcd1234/scene.blend')
        old = apps.get_model('workers', 'Animation').objects.create(
            name='Old Anim', project=project, asset=asset, output_file_pattern='f_####.png',
            start_frame=1, end_frame=2, status='DONE', video_settings=NTSC, video_status='DONE',
            video_file='assets/abcd1234/outputs/old-1/video/old.mp4')
        apps = migrate_to([('workers', '0037_animation_videos')])
        animation = apps.get_model('workers', 'Animation').objects.get(pk=old.pk)
        assert (animation.name, animation.status) == ('Old Anim', 'DONE')
        assert not hasattr(animation, 'video_file')
        assert not apps.get_model('workers', 'AnimationVideo').objects.exists()
        assert old_file.read_bytes() == b'old video'
    finally:
        migrate_to_latest()

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#899: an animation video due while FFmpeg is still being looked for waits for
the answer, and a database error does not lose its build or leave it unfinished.

The build runs in the test's thread; a database error is raised before the
statement reaches the database, and the pauses are recorded, not waited.
"""

import threading
from unittest import mock

import pytest

from tests._database_errors import failing_statements
from workers import video_assembler, video_retry
from workers.models import AnimationVideo
from workers.services.parts_check import registry

from .animation_video_helpers import NTSC, VIDEOS, created, done_animation, done_frames, video_of

READ = r'^SELECT .*FROM \W?workers_animationvideo'
WRITE_RESULT = r'^UPDATE \W?workers_animationvideo\W? SET \W?file'
ANY = f'{READ}|^UPDATE \\W?workers_animationvideo'

pytestmark = pytest.mark.django_db


def _fake_run(cmd, _subject):
    with open(cmd[-1], 'wb') as handle:
        handle.write(b'fake video')
    return True, None


@pytest.fixture(autouse=True)
def run_ffmpeg():
    with mock.patch('workers.video_assembler.run_ffmpeg', side_effect=_fake_run) as run:
        yield run


@pytest.fixture
def due(admin_client, project, asset, settings, tmp_path):
    """A claimed (ASSEMBLING) video whose frames are all done."""
    media = tmp_path / 'media'
    media.mkdir()
    settings.MEDIA_ROOT = str(media)
    animation = created(admin_client, project, asset, video=NTSC)
    done_frames(animation, media, (1, 2, 3))
    done_animation(animation)
    AnimationVideo.objects.filter(animation=animation).update(status='ASSEMBLING')
    return video_of(animation)


@pytest.fixture
def pauses():
    with mock.patch('workers.video_retry.time.sleep') as sleep:
        yield lambda: [call.args[0] for call in sleep.call_args_list]


@pytest.fixture
def ffmpeg_check(monkeypatch):
    """Start a parts check that ends with ``status`` only once a build waits for it."""
    registry._reset_for_tests()
    waited, real_wait = threading.Event(), registry.wait_for_checks

    def start(status):
        def check():
            waited.wait(10)
            return registry.Status(status=status)
        monkeypatch.setattr(registry, '_parts', {'ffmpeg': check})
        monkeypatch.setattr(registry, '_statuses', {'ffmpeg': registry.Status()})
        registry.run_parts_check()

    def wait(timeout):
        waited.set()
        return real_wait(timeout)

    monkeypatch.setattr('workers.services.parts_check.wait_for_checks', wait)
    yield start
    waited.set()
    real_wait(5)
    registry._reset_for_tests()


@pytest.mark.parametrize('found, expected', [
    ('ready', ('DONE', '')), ('failed', ('ERROR', 'FFmpeg is not available on this system.')),
])
def test_899_a_video_due_during_the_ffmpeg_check_waits_for_its_end(due, ffmpeg_check, found, expected):
    """Before the fix both cases ended in the error, at once."""
    ffmpeg_check(found)
    assert registry.get_status('ffmpeg').status == 'installing'
    video_assembler.assemble_animation_video(due.pk)
    due.refresh_from_db()
    assert (due.status, due.error) == expected


class TestDatabaseErrors:

    @pytest.fixture(autouse=True)
    def _ready(self):
        with mock.patch('workers.services.parts_check.get_status', return_value=registry.Status(status='ready')):
            yield

    @pytest.mark.parametrize('statement, runs', [(READ, 1), (WRITE_RESULT, 2)], ids=['first-read', 'result'])
    def test_899_one_error_is_followed_by_another_try(self, due, pauses, run_ffmpeg, statement, runs):
        with failing_statements(statement, 1) as hit:
            video_assembler.assemble_animation_video(due.pk)
        due.refresh_from_db()
        assert len(hit) == 1 and pauses() == [video_retry.PAUSES[0]]
        assert (due.status, due.error, run_ffmpeg.call_count) == ('DONE', '', runs)

    def test_899_errors_that_go_on_end_in_a_stated_error_and_the_delete_works_again(self, admin_client, due, pauses):
        """The four tries fail, then the first two writes of the error too; the row is never left ASSEMBLING."""
        tries = 1 + len(video_retry.PAUSES)
        with failing_statements(ANY, tries + 2):
            video_assembler.assemble_animation_video(due.pk)
        due.refresh_from_db()
        assert (due.status, due.error) == ('ERROR', video_retry.GAVE_UP)
        assert pauses() == [*video_retry.PAUSES, *video_retry.PAUSES[:2]]
        assert admin_client.delete(f'{VIDEOS}{due.pk}/').status_code == 204

    def test_899_a_result_that_was_recorded_is_not_built_again(self, due, run_ffmpeg):
        """The answer to the last write may be lost although it was committed."""
        AnimationVideo.objects.filter(pk=due.pk).update(status='DONE')
        video_assembler.assemble_animation_video(due.pk)
        due.refresh_from_db()
        assert due.status == 'DONE' and run_ffmpeg.call_count == 0

    def test_899_a_stopping_manager_ends_the_wait_for_the_database(self, due, pauses):
        with failing_statements(ANY, 99), mock.patch.object(video_assembler, 'stopping', return_value=True):
            video_assembler.assemble_animation_video(due.pk)
        due.refresh_from_db()
        assert pauses() == [] and due.status == 'ASSEMBLING'  # the next start marks it


@pytest.mark.parametrize('in_transaction, closed', [(True, 0), (False, 1)])
def test_899_a_broken_connection_is_dropped_between_the_tries(pauses, in_transaction, closed):
    with mock.patch.object(video_retry, 'connection', in_atomic_block=in_transaction), \
            mock.patch.object(video_retry, 'close_old_connections') as close:
        video_retry.wait(5)
    assert pauses() == [5] and close.call_count == closed

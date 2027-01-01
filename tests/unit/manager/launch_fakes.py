# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What ``waitress_launcher.launch`` starts and stops, as mocks (not a test module).

The base class of the launch tests: every start step that needs the database, the network or a thread is replaced.
"""
import pytest

from sethlans_manager import waitress_launcher

TUNING = {
    "threads": 16,
    "channel_timeout": 300,
    "connection_limit": 1000,
    "max_request_body_size": 10 * 1024 * 1024 * 1024,
}


class LaunchFakes:

    @pytest.fixture(autouse=True)
    def _limit_bodies(self, mocker):
        """The fake servers are mocks; the real hook's self-test would
        refuse them (it is covered in test_waitress_body_limits)."""
        self.limit_bodies = mocker.patch.object(waitress_launcher, "limit_request_bodies")
        # The ordered stop of real servers: test_waitress_stop_connections (#887).
        self.stopped = []
        mocker.patch.object(waitress_launcher.waitress_connections, "stop",
                            side_effect=lambda servers, threads, _until: self.stopped.append((*servers, *threads)) or [])
        # The build queue's start hook needs the database; it is
        # covered by the sequence video integration tests.
        self.start_hook = mocker.patch("workers.video_startup.on_server_start")
        # Issue #292: the Blender series fetch (network) starts here.
        self.fetch_start = mocker.patch("workers.release_cache_startup.start_release_cache_populate")
        # Issue #294: the parts check (FFmpeg, may download) starts here.
        self.parts_start = mocker.patch("workers.parts_check_startup.start_for_server")
        # Issue #295: the animation video reset (database) runs here.
        self.video_reset = mocker.patch("workers.animation_video_startup.reset_for_server")
        # BS-MGR-5/6: the Blender build cache (database, runner thread) starts
        # here and is stopped on shutdown.
        self.blender_cache_start = mocker.patch("workers.services.blender_cache.runner.start_for_server")
        self.blender_cache_stop = mocker.patch("workers.services.blender_cache.runner.stop")
        # Issue #932: the certificate is compared (database) here.
        self.certificate_check = mocker.patch("workers.services.certificate_alert.check_for_server")
        self.watch_start = mocker.patch("workers.services.worker_watch.start")
        self.watch_stop = mocker.patch("workers.services.worker_watch.stop")
        # VO-ENC-9: running ffmpeg builds are killed on shutdown.
        self.ffmpeg_stop = mocker.patch("workers.video_ffmpeg.stop_all")

    def setup_method(self):
        waitress_launcher._servers.clear()
        waitress_launcher._threads.clear()
        waitress_launcher._shutdown_event.clear()

    def teardown_method(self):
        self.setup_method()

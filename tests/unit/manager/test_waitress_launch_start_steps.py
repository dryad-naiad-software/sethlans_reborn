# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for ``sethlans_manager.waitress_launcher.launch``: the start steps of the serving process."""
from sethlans_manager import waitress_launcher

from .launch_fakes import LaunchFakes


class TestStartSteps(LaunchFakes):

    def test_build_queue_start_hook_runs_once_before_the_listeners(self, mocker, tmp_path):
        """The serving process starts the build queue, once, before serving."""
        events = []
        mocker.patch.object(
            waitress_launcher.waitress, "create_server",
            side_effect=lambda *a, **k: mocker.MagicMock(),
        )
        mocker.patch.object(waitress_launcher, "get_waitress_tuning", return_value={})
        mocker.patch("sethlans_manager.wsgi.application", new=object())
        thread = mocker.MagicMock()
        thread.start.side_effect = lambda: events.append("listener")
        mocker.patch.object(waitress_launcher.threading, "Thread", return_value=thread)
        mocker.patch.object(waitress_launcher, "_install_signal_handlers")
        self.start_hook.side_effect = lambda: events.append("hook")
        waitress_launcher._shutdown_event.set()

        waitress_launcher.launch(public_port=8090, internal_port=8088, ini_path=tmp_path / "manager.ini")
        assert events == ["hook", "listener", "listener"]

    def test_serving_process_runs_its_start_steps_once_before_the_listeners(self, mocker, tmp_path):
        """Issues #292, #294, #295 and #932, BS-MGR-5/BS-MGR-6: the Waitress serving
        process (source, frozen, Docker, ``--dev`` child) resets interrupted
        animation videos, starts the parts check, the Blender series fetch and
        the Blender build cache and compares the certificate, once each, before serving."""
        events = []
        mocker.patch.object(
            waitress_launcher.waitress, "create_server",
            side_effect=lambda *a, **k: mocker.MagicMock(),
        )
        mocker.patch.object(waitress_launcher, "get_waitress_tuning", return_value={})
        mocker.patch("sethlans_manager.wsgi.application", new=object())
        thread = mocker.MagicMock()
        thread.start.side_effect = lambda: events.append("listener")
        mocker.patch.object(waitress_launcher.threading, "Thread", return_value=thread)
        mocker.patch.object(waitress_launcher, "_install_signal_handlers")
        self.fetch_start.side_effect = lambda: events.append("fetch")
        self.parts_start.side_effect = lambda: events.append("parts")
        self.start_hook.side_effect = lambda: events.append("hook")
        self.video_reset.side_effect = lambda: events.append("reset")
        self.blender_cache_start.side_effect = lambda: events.append("blender-cache")
        self.certificate_check.side_effect = lambda: events.append("certificate")
        self.watch_start.side_effect = lambda: events.append("watch")
        waitress_launcher._shutdown_event.set()

        waitress_launcher.launch(public_port=8090, internal_port=8088, ini_path=tmp_path / "manager.ini")
        self.fetch_start.assert_called_once_with()
        self.blender_cache_start.assert_called_once_with()
        # Issue #295: the reset goes first, before any step or request
        # could start or queue a build in this process.
        self.video_reset.assert_called_once_with()
        # Issue #294: the parts check starts (no wait) before the build
        # queue's start hook queues builds that read FFmpeg's status.
        self.parts_start.assert_called_once_with()
        self.certificate_check.assert_called_once_with()
        assert events == ["reset", "parts", "hook", "fetch", "blender-cache", "certificate", "watch",
                          "listener", "listener"]

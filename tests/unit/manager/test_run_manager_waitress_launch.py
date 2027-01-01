# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Unit tests for ``sethlans_manager.waitress_launcher.launch`` — the
dual-listener happy path.

Split from ``test_run_manager_waitress.py`` to respect the 300-line
Python file ceiling. Exercises:

* Two ``waitress.create_server(...)`` calls, one per loopback port,
  both bound to ``127.0.0.1``, both tagged with the correct ``ident``
  and the spec-fixed tuning forwarded verbatim.
* Each listener thread is a daemon with a readable ``name``.
* Shutdown drains both listeners via ``server.close()`` and joins the
  threads, then stops the Blender cache runner.
"""

from __future__ import annotations

import contextlib

import pytest

from sethlans_manager import waitress_launcher

from .launch_fakes import TUNING, LaunchFakes


class TestLaunchDualListeners(LaunchFakes):

    def test_two_waitress_servers_with_correct_binds(
        self, mocker, tmp_path,
    ):
        """``launch`` must create exactly two Waitress servers, both
        bound to loopback, each tagged with the correct ``ident``, and
        the tuning kwargs from ``get_waitress_tuning`` forwarded
        verbatim."""
        fake_server_a = mocker.MagicMock(name="public_server")
        fake_server_b = mocker.MagicMock(name="internal_server")
        create_server = mocker.patch.object(
            waitress_launcher.waitress, "create_server",
            side_effect=[fake_server_a, fake_server_b],
        )
        mocker.patch.object(waitress_launcher, "get_waitress_tuning", return_value=TUNING)
        mocker.patch("sethlans_manager.wsgi.application", new=object())
        thread_cls = mocker.patch.object(
            waitress_launcher.threading, "Thread",
        )
        thread_cls.side_effect = lambda **kwargs: mocker.MagicMock(
            name=kwargs.get("name"),
        )
        mocker.patch.object(
            waitress_launcher, "_install_signal_handlers",
        )
        waitress_launcher._shutdown_event.set()

        waitress_launcher.launch(
            public_port=8090,
            internal_port=8088,
            ini_path=tmp_path / "manager.ini",
        )

        assert create_server.call_count == 2
        first = create_server.call_args_list[0].kwargs
        assert first["host"] == "127.0.0.1"
        assert first["port"] == 8090
        assert first["ident"] == "sethlans-manager-public"
        assert first["threads"] == 16
        assert first["channel_timeout"] == 300
        assert first["connection_limit"] == 1000
        assert first["max_request_body_size"] == 10 * 1024 * 1024 * 1024
        assert "trusted_proxy" not in first
        second = create_server.call_args_list[1].kwargs
        assert second["host"] == "127.0.0.1"
        assert second["port"] == 8088
        assert second["ident"] == "sethlans-manager-loopback"

    def test_listener_threads_are_daemons_with_readable_names(
        self, mocker, tmp_path,
    ):
        mocker.patch.object(
            waitress_launcher.waitress, "create_server",
            side_effect=[mocker.MagicMock(), mocker.MagicMock()],
        )
        mocker.patch.object(waitress_launcher, "get_waitress_tuning", return_value=TUNING)
        mocker.patch("sethlans_manager.wsgi.application", new=object())
        thread_cls = mocker.patch.object(
            waitress_launcher.threading, "Thread",
        )
        thread_cls.side_effect = lambda **kwargs: mocker.MagicMock(
            name=kwargs.get("name"),
        )
        mocker.patch.object(
            waitress_launcher, "_install_signal_handlers",
        )
        waitress_launcher._shutdown_event.set()

        waitress_launcher.launch(
            public_port=8090,
            internal_port=8088,
            ini_path=tmp_path / "manager.ini",
        )

        assert thread_cls.call_count == 2
        public_kwargs = thread_cls.call_args_list[0].kwargs
        internal_kwargs = thread_cls.call_args_list[1].kwargs
        assert public_kwargs["daemon"] is True
        assert internal_kwargs["daemon"] is True
        assert public_kwargs["name"] == "manager-waitress-public"
        assert internal_kwargs["name"] == "manager-waitress-loopback"

    def test_shutdown_drains_both_listeners(
        self, mocker, tmp_path,
    ):
        """After ``launch`` returns, both servers went through the ordered stop with their threads."""
        srv_a = mocker.MagicMock(name="public")
        srv_b = mocker.MagicMock(name="internal")
        mocker.patch.object(
            waitress_launcher.waitress, "create_server",
            side_effect=[srv_a, srv_b],
        )
        mocker.patch.object(waitress_launcher, "get_waitress_tuning", return_value=TUNING)
        mocker.patch("sethlans_manager.wsgi.application", new=object())
        fake_threads = [mocker.MagicMock(), mocker.MagicMock()]
        thread_cls = mocker.patch.object(
            waitress_launcher.threading, "Thread",
        )
        thread_cls.side_effect = fake_threads
        mocker.patch.object(
            waitress_launcher, "_install_signal_handlers",
        )
        waitress_launcher._shutdown_event.set()

        waitress_launcher.launch(
            public_port=8090,
            internal_port=8088,
            ini_path=tmp_path / "manager.ini",
        )
        assert self.stopped == [(srv_a, srv_b, *fake_threads)]

    def test_listeners_get_per_path_body_limits(self, mocker, tmp_path):
        """Issue #260: the public listener limits non-upload paths; the
        internal listener limits every path."""
        srv_a = mocker.MagicMock(name="public")
        srv_b = mocker.MagicMock(name="internal")
        mocker.patch.object(
            waitress_launcher.waitress, "create_server",
            side_effect=[srv_a, srv_b],
        )
        mocker.patch.object(
            waitress_launcher, "get_waitress_tuning", return_value={},
        )
        mocker.patch(
            "sethlans_manager.wsgi.application", new=object(),
        )
        mocker.patch.object(
            waitress_launcher.threading, "Thread",
            side_effect=lambda **kwargs: mocker.MagicMock(),
        )
        mocker.patch.object(
            waitress_launcher, "_install_signal_handlers",
        )
        waitress_launcher._shutdown_event.set()

        waitress_launcher.launch(
            public_port=8090,
            internal_port=8088,
            ini_path=tmp_path / "manager.ini",
        )
        assert self.limit_bodies.call_args_list == [
            mocker.call(srv_a, allow_uploads=True),
            mocker.call(srv_b, allow_uploads=False),
        ]

    @pytest.mark.parametrize("listeners_error, runner_error", [(None, None), (OSError("a"), None), (None, OSError("b"))],
                             ids=["clean", "listeners-raise", "runner-raises"])
    def test_shutdown_stops_the_runner_after_the_listeners(self, mocker, tmp_path, listeners_error, runner_error):
        """BS-MGR-6: on shutdown, after the listeners, the Blender cache runner is stopped
        (a download in progress goes back to QUEUED) and joined for ``BLENDER_CACHE_JOIN_SECONDS``, also when
        stopping the listeners raises.  VO-ENC-9: ffmpeg is killed first.  WM-AL-2: the watch stops last."""
        events = []
        mocker.patch.object(waitress_launcher.waitress, "create_server", side_effect=lambda *a, **k: mocker.MagicMock())
        mocker.patch.object(waitress_launcher, "get_waitress_tuning", return_value={})
        mocker.patch("sethlans_manager.wsgi.application", new=object())
        mocker.patch.object(waitress_launcher.threading, "Thread", side_effect=lambda **kwargs: mocker.MagicMock())
        mocker.patch.object(waitress_launcher, "_install_signal_handlers")

        def stopper(name, error):
            def stop(**kwargs):
                events.append((name, kwargs) if kwargs else name)
                if error:
                    raise error
            return stop
        mocker.patch.object(waitress_launcher, "stop_waitress_listeners", side_effect=stopper("listeners", listeners_error))
        self.blender_cache_stop.side_effect = stopper("runner", runner_error)
        self.watch_stop.side_effect = stopper("watch", None)
        self.ffmpeg_stop.side_effect = lambda: events.append("ffmpeg")
        waitress_launcher._shutdown_event.set()

        with pytest.raises(OSError) if listeners_error or runner_error else contextlib.nullcontext():
            waitress_launcher.launch(public_port=8090, internal_port=8088, ini_path=tmp_path / "manager.ini")
        assert events == ["ffmpeg", "listeners", ("runner", {"join_timeout": waitress_launcher.BLENDER_CACHE_JOIN_SECONDS}),
                          ("watch", {"join_timeout": waitress_launcher.WORKER_WATCH_JOIN_SECONDS})]

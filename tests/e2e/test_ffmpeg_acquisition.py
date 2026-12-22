# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
E2E test for the manager's FFmpeg PATH acquisition path.

Covers spec ``wizard-ffmpeg-rewrite.md`` FR 27-44: system FFmpeg >= 8 ->
source=system, status=ready, against a real Django manager subprocess
(Waitress + Caddy via ``start_manager``); no worker or Blender.

The bundled path is not covered here: the manager runs a bundled binary
only when it matches the pinned archive (issue #611), so nothing can be
pre-staged, and e2e does not download. See the unit tests.
"""

import logging
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from tests.e2e.helpers import admin_login
from tests.e2e.process_manager import (
    ADMIN_PASSWORD,
    ADMIN_USERNAME,
    build_manager_env,
    find_free_port,
    generate_secrets,
    kill_process_tree,
    manager_session,
    setup_database,
    start_manager,
    wait_for_manager,
)

logger = logging.getLogger(__name__)

# The PATH check finishes in <1s on a healthy host; 30s is
# a generous regression ceiling.
STATUS_POLL_TIMEOUT = 30
STATUS_POLL_INTERVAL = 0.5

URL_PATH = "/api/ffmpeg-status/"

# Mirrors parts_check.ffmpeg_download_pkg.verify._VERSION_RE.
_VERSION_RE = re.compile(r"^ffmpeg\s+version\s+n?(\d+)\.", re.IGNORECASE)


def _system_ffmpeg_major() -> int:
    """Return the host's system-FFmpeg major version, or 0 if absent."""
    binary = shutil.which("ffmpeg")
    if not binary:
        return 0
    try:
        result = subprocess.run(
            [binary, "-version"],
            capture_output=True, text=True, timeout=10, shell=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 0
    if result.returncode != 0:
        return 0
    first_line = (result.stdout or "").splitlines()[0:1]
    if not first_line:
        return 0
    match = _VERSION_RE.match(first_line[0])
    if not match:
        return 0
    try:
        return int(match.group(1))
    except (TypeError, ValueError):
        return 0


def _poll_admin_status(session, base_url, timeout=STATUS_POLL_TIMEOUT):
    """Poll until ``ffmpeg.status`` becomes terminal (ready/failed).

    Returns ``(payload, observed_states)`` -- distinct successive
    ``ffmpeg.status`` values seen, surfacing the brief ``installing``
    window if caught before the parts-check thread publishes.
    """
    deadline = time.monotonic() + timeout
    observed_states = []
    last_payload = None
    url = f"{base_url}{URL_PATH}"
    while time.monotonic() < deadline:
        resp = session.get(url, timeout=10)
        resp.raise_for_status()
        # Cache-Control: no-store is a spec invariant.
        assert resp.headers.get("Cache-Control") == "no-store", (
            f"Missing Cache-Control: no-store header on {URL_PATH} "
            f"(got {resp.headers.get('Cache-Control')!r})"
        )
        last_payload = resp.json()
        ffmpeg_block = last_payload.get("ffmpeg") or {}
        state = ffmpeg_block.get("status")
        if state and (not observed_states or observed_states[-1] != state):
            observed_states.append(state)
        if state in ("ready", "failed"):
            return last_payload, tuple(observed_states)
        time.sleep(STATUS_POLL_INTERVAL)
    raise TimeoutError(
        f"FFmpeg status did not reach terminal state in {timeout}s. "
        f"Observed: {observed_states}, last payload: {last_payload}"
    )


def _make_manager_env(temp_dir, port):
    """Build manager env."""
    secrets = generate_secrets()
    db_path = temp_dir / "test_e2e_db.sqlite3"
    media_root = temp_dir / "media"
    media_root.mkdir(parents=True, exist_ok=True)
    env = build_manager_env(
        db_path, media_root,
        secrets["enrollment_key"], secrets["secret_key"], port,
    )
    return env, secrets


@pytest.fixture
def temp_dir_fixture(tmp_path_factory):
    """Per-test tmp directory; cleaned up by pytest after teardown."""
    yield Path(tmp_path_factory.mktemp("e2e_ffmpeg_acq_"))


class TestFFmpegAcquisition:
    """E2E coverage for FFmpeg acquisition."""

    def _boot_manager(self, env, port):
        """Spawn manager + Caddy and return ``(proc, session, base_url)``."""
        base_url = f"https://127.0.0.1:{port}"
        setup_database(env)
        proc = start_manager(env, port)
        try:
            wait_for_manager(base_url, proc=proc)
            session = manager_session(env)
            admin_login(
                session, base_url, ADMIN_USERNAME, ADMIN_PASSWORD,
            )
            return proc, session, base_url
        except Exception:
            kill_process_tree(proc)
            raise

    @pytest.mark.skipif(
        _system_ffmpeg_major() < 8,
        reason=(
            "system ffmpeg < 8.x or absent; PATH happy-path test "
            "requires host FFmpeg >= 8 to exercise the version gate."
        ),
    )
    def test_path_ffmpeg_ready_reports_system_source(
        self, temp_dir_fixture,
    ):
        """PATH happy path: host FFmpeg >= 8 -> source=system, status=ready."""
        port = find_free_port()
        env, _ = _make_manager_env(temp_dir_fixture, port)
        proc, session, base_url = self._boot_manager(env, port)
        try:
            payload, observed = _poll_admin_status(session, base_url)
            ffmpeg = payload.get("ffmpeg")
            assert payload["video_assembly_ready"] is True, payload
            assert ffmpeg is not None, payload
            assert ffmpeg["status"] == "ready", ffmpeg
            assert ffmpeg["source"] == "system", ffmpeg
            assert ffmpeg["error"] is None, ffmpeg
            assert isinstance(ffmpeg["path"], str) and ffmpeg["path"], ffmpeg
            assert "ready" in observed, observed
        finally:
            kill_process_tree(proc)

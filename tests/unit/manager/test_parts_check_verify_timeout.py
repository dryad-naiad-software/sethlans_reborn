# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A timed-out FFmpeg verification is retried, not a broken binary (#411).

``verify_runs`` retries a run that only hit its time limit with the next,
longer limit; a real failure (non-zero exit, missing file) fails at once.
When every attempt timed out the part ends ``failed`` with
``verify_runs_timed_out``, never ``verify_runs_failed``.  The subprocess
runner and the limits are injected, so nothing waits and nothing runs.
"""

from __future__ import annotations

import functools
import platform
import subprocess
from pathlib import Path

import pytest

from workers.services.parts_check import ffmpeg as ffmpeg_part
from workers.services.parts_check import registry
from workers.services.parts_check.ffmpeg_download_pkg import (
    install as install_mod,
    verify as verify_mod,
)

LIMITS = (1.0, 2.0, 3.0)
SUFFIX = ".zip" if platform.system() in ("Windows", "Darwin") else ".tar.xz"
VERSION_OUT = "ffmpeg version 8.1 Copyright (c) 2000-2026\n"


class ScriptedRunner:
    """``subprocess.run`` stand-in: each step is "timeout" or an exit code."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.limits = []
        self.on_call = None

    def __call__(self, argv, **kwargs):
        self.limits.append(kwargs["timeout"])
        if self.on_call is not None:
            self.on_call()
        step = self.steps.pop(0)
        if step == "timeout":
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
        out = VERSION_OUT if kwargs.get("text") else VERSION_OUT.encode()
        return subprocess.CompletedProcess(argv, step, stdout=out, stderr=out[:0])


def _inject(mocker, module, runner):
    """Point ``module``'s verify names at the real ones with ``runner``."""
    for name in ("verify_runs", "parse_major_version"):
        if hasattr(module, name):
            real = getattr(verify_mod, name)
            mocker.patch.object(
                module, name, functools.partial(real, runner=runner, timeouts=LIMITS),
            )


@pytest.fixture(autouse=True)
def reset_registry():
    registry._reset_for_tests()
    yield
    registry._reset_for_tests()


# ---- verify_runs / parse_major_version ------------------------------

def test_411_first_run_timeout_then_success_runs_with_longer_limit():
    runner = ScriptedRunner("timeout", 0)
    assert verify_mod.verify_runs("ffmpeg", runner=runner, timeouts=LIMITS) is True
    assert runner.limits == [1.0, 2.0]


def test_411_every_attempt_timed_out_raises_timed_out_not_false():
    runner = ScriptedRunner("timeout", "timeout", "timeout")
    with pytest.raises(verify_mod.VerifyTimedOutError, match="timed out 3 times"):
        verify_mod.verify_runs("ffmpeg", runner=runner, timeouts=LIMITS)
    assert runner.limits == list(LIMITS)


def test_411_nonzero_exit_fails_at_once_without_retry():
    runner = ScriptedRunner(1, 0)
    assert verify_mod.verify_runs("ffmpeg", runner=runner, timeouts=LIMITS) is False
    assert runner.limits == [1.0]


def test_411_missing_binary_fails_at_once_without_retry(tmp_path):
    def missing(argv, **kwargs):
        missing.calls += 1
        raise FileNotFoundError(argv[0])
    missing.calls = 0
    assert verify_mod.verify_runs(tmp_path / "nope", runner=missing, timeouts=LIMITS) is False
    assert missing.calls == 1


def test_411_parse_major_version_retries_a_timeout():
    runner = ScriptedRunner("timeout", 0)
    assert verify_mod.parse_major_version("ffmpeg", runner=runner, timeouts=LIMITS) == 8


# ---- fresh download (install pipeline) ------------------------------

def _stage_extract_with_binary(archive, dest):
    name = "ffmpeg.exe" if platform.system() == "Windows" else "ffmpeg"
    (Path(dest) / "bin").mkdir(parents=True, exist_ok=True)
    (Path(dest) / "bin" / name).write_bytes(b"\x7fELF")


@pytest.fixture
def pipeline(tmp_path, mocker):
    """Stub the download and extract; ``verify_runs`` stays real."""
    install_dir = tmp_path / "data" / "bin" / "ffmpeg" / "8.1"
    tmp_archive = install_dir.with_name(install_dir.name + ".tmp" + SUFFIX)
    mocker.patch.object(
        install_mod, "_resolve_paths",
        return_value=(install_dir, tmp_archive, "https://example.invalid/f" + SUFFIX, "a" * 64),
    )
    mocker.patch.object(install_mod, "get_platform_id", return_value="linux-x64")
    mocker.patch.object(install_mod, "_check_placeholders", return_value=True)
    mocker.patch.object(
        install_mod, "stream_download",
        side_effect=lambda url, dest: Path(dest).write_bytes(b"archive"),
    )
    mocker.patch.object(install_mod, "verify_sha256")
    mocker.patch.object(install_mod, "extract_archive", side_effect=_stage_extract_with_binary)
    return {"dir": install_dir, "tmp": tmp_archive}


def _install(mocker, pipeline, runner):
    _inject(mocker, install_mod, runner)
    return install_mod.download_and_install_bundled(pipeline["dir"])


def test_411_download_first_run_timeout_then_success_ends_ready(mocker, pipeline):
    status = _install(mocker, pipeline, ScriptedRunner("timeout", 0))
    assert status.status == "ready" and status.source == "bundled"
    assert Path(status.path).is_file()


def test_411_download_repeated_timeouts_end_failed_timed_out(mocker, pipeline):
    status = _install(mocker, pipeline, ScriptedRunner(*["timeout"] * 3))
    assert status.status == "failed"
    assert status.error == "verify_runs_timed_out"
    assert not pipeline["tmp"].exists()
    assert not pipeline["dir"].with_name("8.1.partial").exists()


def test_411_part_stays_installing_while_a_timeout_is_retried(mocker, pipeline):
    runner = ScriptedRunner("timeout", 0)
    seen = []
    runner.on_call = lambda: seen.append(registry.get_status("ffmpeg").status)
    _inject(mocker, install_mod, runner)
    registry._run_one(
        "ffmpeg", lambda: install_mod.download_and_install_bundled(pipeline["dir"]),
    )
    assert seen == ["installing", "installing"]
    assert registry.get_status("ffmpeg").status == "ready"


# ---- check_ffmpeg: cached binary, PATH, override --------------------

@pytest.fixture
def isolate(tmp_path, mocker):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    mocker.patch.object(ffmpeg_part, "get_data_dir", return_value=data_dir)
    mocker.patch.object(ffmpeg_part, "cleanup_stale_partials")
    mocker.patch.object(ffmpeg_part, "matches_pinned_archive", return_value=True)
    reader = mocker.patch.object(ffmpeg_part, "_read_manager_ini_override", return_value=None)
    which = mocker.patch("workers.services.parts_check.ffmpeg.shutil.which", return_value=None)
    download = mocker.patch.object(ffmpeg_part, "download_and_install_bundled")
    return {"reader": reader, "which": which, "download": download}


def test_411_cached_binary_timeouts_fail_timed_out_without_redownload(mocker, isolate):
    mocker.patch.object(ffmpeg_part, "get_ffmpeg_binary", return_value=Path("/c/ffmpeg"))
    _inject(mocker, ffmpeg_part, ScriptedRunner(*["timeout"] * 3))
    status = ffmpeg_part.check_ffmpeg()
    assert (status.status, status.error) == ("failed", "verify_runs_timed_out")
    isolate["download"].assert_not_called()


def test_411_cached_binary_slow_first_run_ends_ready(mocker, isolate):
    mocker.patch.object(ffmpeg_part, "get_ffmpeg_binary", return_value=Path("/c/ffmpeg"))
    _inject(mocker, ffmpeg_part, ScriptedRunner("timeout", 0))
    assert ffmpeg_part.check_ffmpeg().status == "ready"


def test_411_override_timeouts_fail_timed_out_not_unverifiable(mocker, isolate, tmp_path):
    binary = tmp_path / "ffmpeg"
    binary.write_bytes(b"\x7fELF")
    isolate["reader"].return_value = str(binary)
    _inject(mocker, ffmpeg_part, ScriptedRunner(*["timeout"] * 3))
    assert ffmpeg_part.check_ffmpeg().error == "verify_runs_timed_out"


def test_411_override_version_read_timeouts_fail_timed_out(mocker, isolate, tmp_path):
    """#411: verify_runs passes, then every parse_major_version attempt times out."""
    binary = tmp_path / "ffmpeg"
    binary.write_bytes(b"\x7fELF")
    isolate["reader"].return_value = str(binary)
    runner = ScriptedRunner(0, "timeout", "timeout", "timeout")
    _inject(mocker, ffmpeg_part, runner)
    status = ffmpeg_part.check_ffmpeg()
    assert (status.status, status.error) == ("failed", "verify_runs_timed_out")
    assert runner.limits == [1.0, *LIMITS]


def test_411_path_binary_timeouts_fall_through_to_bundled(mocker, isolate):
    isolate["which"].return_value = "/usr/bin/ffmpeg"
    mocker.patch.object(ffmpeg_part, "get_ffmpeg_binary", return_value=None)
    _inject(mocker, ffmpeg_part, ScriptedRunner(*["timeout"] * 3))
    ready = registry.Status(status="ready", source="bundled", version="8.1", path="/b")
    isolate["download"].return_value = ready
    assert ffmpeg_part.check_ffmpeg() == ready

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""FFmpeg download retry (issue #513)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import requests

from workers.services.parts_check.ffmpeg_download_pkg import (
    download as download_mod,
    install as install_mod,
)
from workers.services.parts_check.ffmpeg_download_pkg.download import (
    ChecksumMismatchError,
    DownloadFailedError,
)
from tests.unit.manager.test_parts_check_checksum_backoff_install import (  # noqa: F401
    pipeline, install_dir,
)


@pytest.fixture
def sleeps(mocker):
    return mocker.patch.object(install_mod, "_sleep")


def _status(code):
    resp = MagicMock()
    resp.status_code = code
    resp.raise_for_status.side_effect = requests.HTTPError(response=resp)
    return resp


def test_transient_failure_then_success_installs(install_dir, pipeline, sleeps):  # noqa: F811
    """#513: one transient failure is retried after a wait and installs."""
    good = pipeline["download"].side_effect
    pipeline["download"].side_effect = [DownloadFailedError("flaky"), good]
    status = install_mod.download_and_install_bundled(install_dir)
    assert status.status == "ready"
    assert pipeline["download"].call_count == 2
    assert [c.args[0] for c in sleeps.call_args_list] == [10]


def test_three_transient_failures_give_download_failed(install_dir, pipeline, sleeps):  # noqa: F811
    """#513: after 3 attempts the failure is final."""
    pipeline["download"].side_effect = DownloadFailedError("flaky")
    status = install_mod.download_and_install_bundled(install_dir)
    assert status.error == "download_failed"
    assert pipeline["download"].call_count == 3
    assert [c.args[0] for c in sleeps.call_args_list] == [10, 30]


def test_non_retryable_failure_is_not_retried(install_dir, pipeline, sleeps):  # noqa: F811
    """#513: a 4xx style failure makes one attempt and no wait."""
    pipeline["download"].side_effect = DownloadFailedError("gone", retryable=False)
    status = install_mod.download_and_install_bundled(install_dir)
    assert status.error == "download_failed"
    assert pipeline["download"].call_count == 1
    sleeps.assert_not_called()


def test_checksum_mismatch_is_not_retried(install_dir, pipeline, sleeps):  # noqa: F811
    """#513: a checksum mismatch downloads once (its own back-off applies)."""
    pipeline["verify"].side_effect = ChecksumMismatchError("bad", expected="a", actual="b")
    status = install_mod.download_and_install_bundled(install_dir)
    assert status.error == "checksum_mismatch"
    assert pipeline["download"].call_count == 1
    sleeps.assert_not_called()


@pytest.mark.parametrize("code, retryable", [(404, False), (429, True), (503, True)])
def test_stream_download_maps_http_status(mocker, tmp_path, code, retryable):
    """#513: a 4xx is not retryable, except the temporary 408/429; a 5xx is."""
    mocker.patch.object(download_mod.requests, "get").return_value.__enter__.return_value = _status(code)
    with pytest.raises(DownloadFailedError) as info:
        download_mod.stream_download("https://example.invalid/x", tmp_path / "x")
    assert info.value.retryable is retryable


@pytest.mark.parametrize("exc", [requests.ConnectionError, requests.Timeout, requests.exceptions.SSLError])
def test_stream_download_connection_errors_are_retryable(mocker, tmp_path, exc):
    """#513: connection, timeout and TLS errors are retryable."""
    mocker.patch.object(download_mod.requests, "get", side_effect=exc("boom"))
    with pytest.raises(DownloadFailedError) as info:
        download_mod.stream_download("https://example.invalid/x", tmp_path / "x")
    assert info.value.retryable is True

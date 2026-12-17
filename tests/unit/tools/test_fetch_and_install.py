# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for ``caddy_fetch.download.fetch_and_install``.

End-to-end (module-local): download (mocked) -> verify -> extract ->
install.  Split out from ``test_download.py`` to keep each file under
the 300-line Python ceiling.
"""

from __future__ import annotations

import pytest

from caddy_fetch import download as dl_mod
from caddy_fetch.exceptions import IntegrityError

from ._download_helpers import FakeResponse, build_targz, sha256


URL = "https://example.test/caddy.tar.gz"


def _archive(tmp_path, content: bytes) -> bytes:
    return build_targz(
        tmp_path, {"caddy": content}, name="src.tar.gz",
    ).read_bytes()


def _patch_urlopen(mocker, payload: bytes):
    return mocker.patch(
        "caddy_fetch.download.urllib.request.urlopen",
        side_effect=lambda *a, **k: FakeResponse(payload),
    )


def _fetch(archive_bytes, target, binary: bytes, **kwargs):
    return dl_mod.fetch_and_install(
        URL, sha256(archive_bytes), target,
        expected_binary_sha256=sha256(binary), **kwargs,
    )


class TestFetchAndInstallHappyPath:

    def test_installs_binary_when_target_absent(self, tmp_path, mocker):
        archive_bytes = _archive(tmp_path, b"hello caddy")
        mock_urlopen = _patch_urlopen(mocker, archive_bytes)

        target = tmp_path / "dest" / "caddy"
        result = _fetch(archive_bytes, target, b"hello caddy")
        assert result == target
        assert target.read_bytes() == b"hello caddy"
        mock_urlopen.assert_called_once()


class TestFetchAndInstallSha256Mismatch:

    def test_archive_mismatch_raises_and_leaves_cached_file(self, tmp_path, mocker):
        archive_bytes = _archive(tmp_path, b"data")
        _patch_urlopen(mocker, archive_bytes)
        target = tmp_path / "dest" / "caddy"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"cached")
        with pytest.raises(IntegrityError, match="SHA-256 mismatch"):
            dl_mod.fetch_and_install(
                URL, "deadbeef" * 8, target,
                expected_binary_sha256=sha256(b"data"),
            )
        assert target.read_bytes() == b"cached"

    def test_binary_mismatch_is_refused_and_not_installed(
        self, tmp_path, mocker,
    ):
        """#534: the archive hash matches but the extracted binary is not
        the pinned one; nothing is written to the target."""
        archive_bytes = _archive(tmp_path, b"unexpected binary")
        _patch_urlopen(mocker, archive_bytes)
        target = tmp_path / "dest" / "caddy"
        with pytest.raises(IntegrityError, match="SHA-256 mismatch"):
            _fetch(archive_bytes, target, b"the pinned binary")
        assert not target.exists()


class TestFetchAndInstallIdempotence:
    """The skip is decided by the lock's ``binary_sha256`` alone (#534)."""

    def test_second_fetch_with_intact_binary_does_not_download(
        self, tmp_path, mocker,
    ):
        archive_bytes = _archive(tmp_path, b"legit")
        mock_urlopen = _patch_urlopen(mocker, archive_bytes)
        target = tmp_path / "dest" / "caddy"

        _fetch(archive_bytes, target, b"legit")
        _fetch(archive_bytes, target, b"legit")
        assert mock_urlopen.call_count == 1
        assert target.read_bytes() == b"legit"

    def test_changed_binary_downloads_again(self, tmp_path, mocker):
        archive_bytes = _archive(tmp_path, b"legit")
        mock_urlopen = _patch_urlopen(mocker, archive_bytes)
        target = tmp_path / "dest" / "caddy"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"tampered")

        _fetch(archive_bytes, target, b"legit")
        mock_urlopen.assert_called_once()
        assert target.read_bytes() == b"legit"

    def test_other_binary_pin_downloads_again(self, tmp_path, mocker):
        """A lock bump (new ``binary_sha256``) replaces the cached binary."""
        old, new = b"old caddy", b"new caddy"
        target = tmp_path / "dest" / "caddy"
        target.parent.mkdir(parents=True)
        target.write_bytes(old)
        new_archive = _archive(tmp_path, new)
        mock_urlopen = _patch_urlopen(mocker, new_archive)

        _fetch(new_archive, target, new)
        mock_urlopen.assert_called_once()
        assert target.read_bytes() == new

    def test_idempotent_skip_false_forces_download(self, tmp_path, mocker):
        archive_bytes = _archive(tmp_path, b"fresh2")
        mock_urlopen = _patch_urlopen(mocker, archive_bytes)
        target = tmp_path / "dest" / "caddy"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"fresh2")

        _fetch(archive_bytes, target, b"fresh2", idempotent_skip=False)
        mock_urlopen.assert_called_once()

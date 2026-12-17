# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Archive download, SHA-256 verification, and safe extraction."""

from __future__ import annotations

import logging
import os
import shutil
import stat
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from .exceptions import IntegrityError
from .gpg import verify_gpg
from .hashing import sha256_of

logger = logging.getLogger("fetch_caddy")


def download_archive(url: str, dest: Path) -> None:
    """Download ``url`` to ``dest`` using stdlib urllib (HTTPS verified).

    urllib uses the system CA store and verifies HTTPS certificates by
    default — no extra flag needed. Writes to a ``.partial`` sidecar and
    atomically renames on success to avoid surfacing partial files if
    the network drops mid-transfer.
    """
    logger.info("Downloading %s -> %s", url, dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_suffix = f".{os.getpid()}.partial"
    tmp = dest.with_suffix(dest.suffix + tmp_suffix)
    try:
        with urllib.request.urlopen(url, timeout=120) as resp:
            with tmp.open("wb") as out:
                shutil.copyfileobj(resp, out, length=65536)
        tmp.replace(dest)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def verify_sha256(path: Path, expected: str) -> None:
    """Raise :class:`IntegrityError` unless ``path`` hashes to ``expected``."""
    actual = sha256_of(path)
    if actual.lower() != expected.lower():
        raise IntegrityError(
            f"SHA-256 mismatch for {path.name}: "
            f"expected {expected}, got {actual}"
        )


def _assert_within(member_path: Path, dest_resolved: Path, name: str) -> None:
    """Raise ``ValueError`` if ``member_path`` is not inside ``dest_resolved``.

    Uses the ``Path.relative_to`` idiom rather than string ``startswith``:
    on Windows, ``C:\\build\\caddy-evil`` has ``C:\\build\\caddy`` as a
    string prefix but is a **sibling** directory, not a child. The
    ``relative_to`` check rejects sibling collisions correctly.
    """
    try:
        member_path.relative_to(dest_resolved)
    except ValueError as exc:
        raise ValueError(
            f"Refusing entry that escapes dest: {name!r}"
        ) from exc


def _safe_extract_tar(archive: Path, dest: Path) -> None:
    dest_resolved = dest.resolve()
    with tarfile.open(archive, "r:*") as tar:
        for member in tar.getmembers():
            member_path = (dest_resolved / member.name).resolve()
            _assert_within(member_path, dest_resolved, member.name)
        tar.extractall(path=str(dest_resolved), filter="data")


def _safe_extract_zip(archive: Path, dest: Path) -> None:
    dest_resolved = dest.resolve()
    with zipfile.ZipFile(archive, "r") as zf:
        for name in zf.namelist():
            member_path = (dest_resolved / name).resolve()
            _assert_within(member_path, dest_resolved, name)
        zf.extractall(path=str(dest_resolved))


def _mark_executable(path: Path) -> None:
    """chmod +x on POSIX; no-op on Windows (PE does not need the bit)."""
    if os.name == "nt":
        return
    mode = path.stat().st_mode
    path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def extract_archive(archive: Path, dest: Path) -> Path:
    """Extract ``archive`` and return the path of the ``caddy[.exe]`` binary.

    Caddy release archives are flat (the binary at the archive root),
    but we still scan the extraction directory so a future layout change
    upstream does not silently break us.
    """
    dest.mkdir(parents=True, exist_ok=True)
    suffix = "".join(archive.suffixes)
    if suffix.endswith(".tar.gz") or suffix.endswith(".tgz"):
        _safe_extract_tar(archive, dest)
    elif suffix.endswith(".zip"):
        _safe_extract_zip(archive, dest)
    else:
        raise ValueError(f"Unsupported archive type: {archive.name}")

    for name in ("caddy.exe", "caddy"):
        candidate = dest / name
        if candidate.is_file():
            _mark_executable(candidate)
            return candidate
    for candidate in dest.rglob("caddy*"):
        if candidate.name in ("caddy", "caddy.exe") and candidate.is_file():
            _mark_executable(candidate)
            return candidate
    raise FileNotFoundError(
        f"No caddy binary found inside {archive.name} after extraction"
    )


def install_binary(
    archive: Path, target_binary: Path, work_dir: Path,
    expected_binary_sha256: str,
) -> Path:
    """Extract ``archive`` into ``work_dir``, check the binary, copy it.

    The extracted binary is hashed in ``work_dir`` and must equal
    ``expected_binary_sha256`` before anything is written to
    ``target_binary``.
    """
    extracted = extract_archive(archive, work_dir)
    verify_sha256(extracted, expected_binary_sha256)
    target_binary.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(extracted, target_binary)
    _mark_executable(target_binary)
    return target_binary


def fetch_and_install(
    url: str,
    expected_sha256: str,
    target_binary: Path,
    *,
    expected_binary_sha256: str,
    idempotent_skip: bool = True,
    signature_url: str | None = None,
) -> Path:
    """Idempotent download -> verify -> extract -> verify -> install.

    ``expected_sha256`` pins the release archive and
    ``expected_binary_sha256`` pins the binary extracted from it; both
    come from ``caddy.lock`` (git). With ``idempotent_skip`` (default) the
    download is skipped when ``target_binary`` already hashes to
    ``expected_binary_sha256`` (#534). Any other existing file (stale,
    corrupted or replaced) is re-downloaded.

    A fresh download must match ``expected_sha256`` (else
    :class:`IntegrityError`), and the extracted binary must match
    ``expected_binary_sha256`` (else :class:`IntegrityError`) before it is
    copied to ``target_binary``; a refused binary is never installed.
    """
    if idempotent_skip and target_binary.is_file():
        try:
            actual = sha256_of(target_binary)
        except OSError as exc:
            logger.warning(
                "Could not hash existing %s (%s); re-downloading.",
                target_binary, exc,
            )
        else:
            if actual.lower() == expected_binary_sha256.lower():
                logger.info(
                    "Caddy already present at %s with the locked SHA-256; "
                    "skipping download.", target_binary,
                )
                _mark_executable(target_binary)
                return target_binary
            logger.warning(
                "Existing binary at %s has SHA-256 %s but caddy.lock "
                "expects %s; re-downloading.",
                target_binary, actual, expected_binary_sha256,
            )

    target_binary.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="fetch_caddy_") as tmpdir:
        tmp = Path(tmpdir)
        archive_name = url.rsplit("/", 1)[-1]
        archive_path = tmp / archive_name
        download_archive(url, archive_path)
        verify_sha256(archive_path, expected_sha256)
        # GPG verification runs against the archive (upstream .asc
        # signatures are over the archive blob), before extraction.
        # Passing signature_url=None makes this a best-effort warning.
        if signature_url is not None:
            verify_gpg(archive_path, signature_url)
        install_binary(
            archive_path, target_binary, tmp, expected_binary_sha256,
        )

    logger.info("Installed caddy -> %s", target_binary)
    return target_binary

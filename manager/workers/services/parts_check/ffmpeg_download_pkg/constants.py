# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Pinned FFmpeg version, download URLs, and SHA-256 digests.

These constants are the single source of truth for which FFmpeg build
the manager bundles.  Updating means changing **all** of:

    FFMPEG_VERSION            (the major.minor pin, the same series on
                               every platform; names the install folder)
    FFMPEG_URLS[platform_id]  (the exact upstream URL; the BtbN ones
                               are built from BTBN_RELEASE_TAG and
                               BTBN_ASSETS, the macOS ones from
                               MACOS_BUILDS)
    FFMPEG_SHA256[platform_id] (the SHA-256 of that URL's payload)
    FFMPEG_SOURCES[release]   (where the source of that release is;
                               goes into the installers' notice)

There is no per-job version selection.  There is no runtime fallback
to an older version on hash mismatch.  A mismatch is a hard failure;
re-pinning is a release-process action, not a runtime decision.

Sources (carried forward from spec FR §40-44):
    - BtbN/FFmpeg-Builds (Windows, Linux x86_64, Linux ARM64), pinned
      to one dated month-end ``autobuild-*`` release (see below)
    - ffmpeg.martin-riedl.de (macOS), one native build per kind of
      Mac: arm64 for Apple Silicon, x86_64 for Intel (#836)

Why a dated month-end BtbN release, not ``latest``
--------------------------------------------------
BtbN rebuilds the ``latest`` release every day, so the bytes (and the
SHA-256) behind a ``latest/...`` URL change under a fixed pin and every
new install fails ``checksum_mismatch``.  Each daily build is also
published as a dated ``autobuild-YYYY-MM-DD-HH-MM`` release whose
assets do not change.  BtbN keeps the daily dated releases for about
two weeks, but keeps the month-end ones for about two years, so we pin
a month-end release.

Pins taken 2026-11-23 from ``autobuild-2026-10-31-12-59`` (FFmpeg
n8.1.3).  Digests are GitHub's asset digests, cross-checked against
that release's ``checksums.sha256``.

Re-pinning the BtbN builds
--------------------------
1. Pick a newer month-end release ``autobuild-YYYY-MM-DD-HH-MM`` on
   https://github.com/BtbN/FFmpeg-Builds/releases that still ships an
   ``n<FFMPEG_VERSION>`` GPL build for every BtbN platform below.
2. Set ``BTBN_RELEASE_TAG`` and the three ``BTBN_ASSETS`` names.
3. Take the three digests from that release's ``checksums.sha256``
   and update ``FFMPEG_SHA256``.
4. Give the new release its ``FFMPEG_SOURCES`` entry: the FFmpeg commit
   of the asset names and the commit the release tag points at.
5. Run ``tools/check_ffmpeg_pins.py``, which downloads every pinned
   URL and checks its digest.

Re-pinning the macOS builds
---------------------------
1. Pick a release of the ``FFMPEG_VERSION`` series from the history
   pages, one per architecture:
   https://ffmpeg.martin-riedl.de/info/history/macos/arm64/release
   https://ffmpeg.martin-riedl.de/info/history/macos/amd64/release
   Never a ``/redirect/latest/`` URL.
2. Set both ``MACOS_BUILDS`` entries, compute both digests from the
   downloaded files and compare them with the ``ffmpeg.zip.sha256``
   beside each.
3. Give both releases their ``FFMPEG_SOURCES`` entry: the last build
   script commit before the build whose ``version/`` files equal the
   ``versions.txt`` beside each download.
4. Run ``tools/check_ffmpeg_pins.py``. The ``ffmpeg-pins`` workflow
   then checks on a Mac of each kind that the build is native and
   encodes every video preset.

The provider has announced that it makes no Intel release builds from
January 2027 on; older releases were still there on 2026-12-30. A newer
``macos-x64`` pin may then need another source.

The bundled build is the **GPL** FFmpeg with libx264 / libx265 /
libvpx / prores_ks.  License-compatible with our GPL-2.0-or-later
project.
"""

from __future__ import annotations

import platform
from typing import NamedTuple, Optional


# Pinned FFmpeg series.  Bumping this constant means bumping the
# checksum constants below in lock-step.  The patch release may differ
# per platform (it is in each URL below).
FFMPEG_VERSION = "8.1"


# The literal sentinel that v1 of this module accepted.  v2+ rejects
# it: any constant equal to this string, or empty, or None, makes the
# parts-check fail with error="placeholder_sha".
PLACEHOLDER_SENTINEL = "PLACEHOLDER_FILL_AT_RELEASE"


# ---- Download URLs (FR §40-44) -------------------------------------
#
# BtbN: one dated month-end ``autobuild-*`` release (immutable assets,
# kept about two years).  Never ``latest``: it is rebuilt daily.  We
# pin the n8.1 GPL static builds.
#
# macOS: ffmpeg.martin-riedl.de keeps every release under its own
# ``<build time>_<version>`` folder.  Each file holds one architecture,
# so the two kinds of Mac have different files (#836).  The site is
# single-maintainer; the documented fallback is to mirror to a
# project-owned GitHub release.  Mirror migration is a release-process
# action, never a runtime fallback.

BTBN_RELEASE_TAG = "autobuild-2026-10-31-12-59"

BTBN_DOWNLOAD_BASE = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/"
    f"{BTBN_RELEASE_TAG}/"
)

BTBN_ASSETS: dict[str, str] = {
    "windows-x64": "ffmpeg-n8.1.3-27-g8dca1586f4-win64-gpl-8.1.zip",
    "linux-x64": "ffmpeg-n8.1.3-27-g8dca1586f4-linux64-gpl-8.1.tar.xz",
    "linux-arm64": "ffmpeg-n8.1.3-27-g8dca1586f4-linuxarm64-gpl-8.1.tar.xz",
}

MACOS_DOWNLOAD_BASE = "https://ffmpeg.martin-riedl.de/download/macos/"

MACOS_BUILDS: dict[str, str] = {
    "macos-arm64": "arm64/1783011502_8.1.2",
    "macos-x64": "amd64/1783018342_8.1.2",
}

# The Apple Developer team that signs both builds (Martin Riedl).  The
# published checksums come from the same server as the files, so the
# signature is the only independent sign of their origin.  Checked on a
# Mac by ``tools/ci/check_mac_ffmpeg.py``, not by the manager.
MACOS_SIGNER_TEAM_ID = "KU3N25YGLU"

FFMPEG_URLS: dict[str, str] = {
    **{pid: BTBN_DOWNLOAD_BASE + asset for pid, asset in BTBN_ASSETS.items()},
    **{pid: f"{MACOS_DOWNLOAD_BASE}{build}/ffmpeg.zip" for pid, build in MACOS_BUILDS.items()},
}


# ---- Pinned SHA-256 digests ----------------------------------------
#
# Each digest corresponds to the upstream URL above with the same key.
#
# BtbN digests: taken 2026-11-23 from the GitHub asset digests of
# ``autobuild-2026-10-31-12-59`` and cross-checked against that
# release's own ``checksums.sha256``:
#   https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-10-31-12-59/checksums.sha256
#
# macOS digests: computed 2026-12-30 from the downloaded files; both
# equal the ``ffmpeg.zip.sha256`` the site publishes beside each file.
#
# A mismatch at runtime is a hard failure (error="checksum_mismatch").
# An empty string / None / PLACEHOLDER_SENTINEL value is a hard failure
# at boot (error="placeholder_sha").

FFMPEG_SHA256: dict[str, str] = {
    # BTBN_DOWNLOAD_BASE + ffmpeg-n8.1.3-27-g8dca1586f4-win64-gpl-8.1.zip
    "windows-x64":
        "401dffcf14c301082e1fc03b0bc876b92ea676bfc521fc56e80a1537d137034f",
    # BTBN_DOWNLOAD_BASE + ffmpeg-n8.1.3-27-g8dca1586f4-linux64-gpl-8.1.tar.xz
    "linux-x64":
        "41e9c565594c390622cf968d82fa4135d9e9a11d06c1515644288cbc844e3380",
    # BTBN_DOWNLOAD_BASE + ffmpeg-n8.1.3-27-g8dca1586f4-linuxarm64-gpl-8.1.tar.xz
    "linux-arm64":
        "a08c0ee6e1c4e02139344b303002dcc7c37cf125d639f1fbd15dabee40fcb525",
    # MACOS_DOWNLOAD_BASE + arm64/1783011502_8.1.2/ffmpeg.zip (arm64 only)
    "macos-arm64":
        "ef1aa60006c7b77ce170c1608c08d8e4ba1c30c5746f2ac986ded932d0ac2c3c",
    # MACOS_DOWNLOAD_BASE + amd64/1783018342_8.1.2/ffmpeg.zip (x86_64 only)
    "macos-x64":
        "a52ef43883f44c219766d4b3bdde4e635b35465d0b704c01c3a0566b59775df9",
}


# ---- Source references (#835) --------------------------------------
#
# The installers hand out the program under the GPL, so they must say
# where its source is (``tools/ffmpeg_notice.py`` writes the notice).
# The keys are the release part of the pinned URLs, written out: a new
# pin without its own entry then fails a test and stops the build.
#
# BtbN: the commit the release tag points at.  The repository now lives
# under another owner name; the old address redirects.
#
# macOS: the site names no revision.  The commit is the last one before
# the build stamps (2026-07-02 16:58 and 18:52 UTC), it raised FFmpeg to
# 8.1.2, and its ``version/`` files equal every library version in the
# ``versions.txt`` beside both downloads.  Only x264 has no version file.


class SourceReference(NamedTuple):
    """Where the source of one pinned release is."""

    ffmpeg: str
    build_scripts: str
    remark: str = ""


_BTBN_SOURCE = SourceReference(
    ffmpeg="https://github.com/FFmpeg/FFmpeg, commit 8dca1586f468bfcbb78ae3ed618af1361d9f140a",
    build_scripts="https://github.com/FFmpeg-Builds/FFmpeg-Builds, commit 5031c6f1082414e53688d39e521849905071070d",
)
_MACOS_SOURCE = SourceReference(
    ffmpeg="https://ffmpeg.org/releases/ffmpeg-8.1.2.tar.bz2",
    build_scripts="https://git.martin-riedl.de/ffmpeg/build-script, commit bb1d6db29cee948f9685bcd69e6caf17d960662b",
    remark="These scripts take x264 from the master branch of https://code.videolan.org/videolan/x264\n"
           "as it was on the day of the build, 2 July 2026.",
)

FFMPEG_SOURCES: dict[str, SourceReference] = {
    "autobuild-2026-10-31-12-59": _BTBN_SOURCE,
    "arm64/1783011502_8.1.2": _MACOS_SOURCE,
    "amd64/1783018342_8.1.2": _MACOS_SOURCE,
}


def get_platform_id() -> Optional[str]:
    """Return the platform identifier matching FFMPEG_URLS keys.

    Returns ``None`` for unsupported platform/arch combinations; the
    caller fails closed with error="download_failed" (transport-bucket
    catch-all) since there is no archive to fetch.
    """
    system = platform.system().lower()
    arch = platform.machine().lower()
    if system == "windows":
        return "windows-x64"
    if system == "linux":
        if arch in ("aarch64", "arm64"):
            return "linux-arm64"
        return "linux-x64"
    if system == "darwin":
        if "arm" in arch or "aarch64" in arch:
            return "macos-arm64"
        return "macos-x64"
    return None


def is_placeholder(digest: Optional[str]) -> bool:
    """Return True if ``digest`` is missing, empty, or the sentinel."""
    if digest is None:
        return True
    if not digest:
        return True
    return digest == PLACEHOLDER_SENTINEL


def ffmpeg_binary_name() -> str:
    """Return the platform-specific FFmpeg binary file name."""
    return "ffmpeg.exe" if platform.system() == "Windows" else "ffmpeg"

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Check the pinned FFmpeg on a real Mac (issue #836).

Installs it with the manager's own installer (download, SHA-256, extract,
first run) into a scratch folder, then checks that

- the program holds this Mac's own architecture and no other,
- its code signature is intact and comes from the pinned Apple Developer
  team,
- it makes a readable video with every preset the manager offers.

Usage (from the repo root, with manager/requirements.txt installed):

    python tools/ci/check_mac_ffmpeg.py

Exit 0 when all of it holds, else 1 with the reason. Changes nothing
outside the scratch folder.
"""

from __future__ import annotations

import platform
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO_ROOT), str(REPO_ROOT / "manager")]

from PIL import Image  # noqa: E402

from workers.constants_video import VIDEO_PRESETS  # noqa: E402
from workers.services.parts_check.ffmpeg_download_pkg.constants import MACOS_SIGNER_TEAM_ID  # noqa: E402
from workers.services.parts_check.ffmpeg_download_pkg.install import download_and_install_bundled  # noqa: E402
from workers.video_ffmpeg import build_ffmpeg_command, build_probe_command  # noqa: E402

FRAMES = 3
RUN_TIMEOUT_S = 120


class CheckFailed(Exception):
    """The pinned FFmpeg is not what this Mac needs."""


def _run(cmd: list[str]) -> str:
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=RUN_TIMEOUT_S)
    if result.returncode != 0:
        raise CheckFailed(f"{Path(cmd[0]).name} exited {result.returncode}: {result.stderr[-2000:]}")
    return result.stdout


def check_native(binary: str) -> None:
    archs = _run(["lipo", "-archs", binary]).split()
    if archs != [platform.machine()]:
        raise CheckFailed(f"built for {archs}, this Mac is {platform.machine()}")
    # The certificate chain must end at Apple and name the team.
    signer = f'anchor apple generic and certificate leaf[subject.OU] = "{MACOS_SIGNER_TEAM_ID}"'
    _run(["codesign", "--verify", "--strict", f"-R={signer}", binary])
    print(f"OK       native ({archs[0]}), signed by {MACOS_SIGNER_TEAM_ID}")


def check_presets(binary: str, folder: Path) -> None:
    """Encode a few frames with every preset, with the manager's own commands."""
    for number in range(1, FRAMES + 1):
        Image.new("RGB", (64, 48), (number * 60, 40, 90)).save(folder / f"f_{number:04d}.png")
    for name, preset in VIDEO_PRESETS.items():
        video = str(folder / f"{name}.{preset['container']}")
        encode = build_ffmpeg_command(str(folder / "f_%04d.png"), video, {**preset, "framerate": 24})
        _run([binary, *encode[1:]])
        packets = [line for line in _run([binary, *build_probe_command(video)[1:]]).splitlines()
                   if line and not line.startswith("#")]
        if len(packets) != FRAMES:
            raise CheckFailed(f"{name}: {len(packets)} frames in the video, expected {FRAMES}")
        print(f"OK       {name} ({preset['codec']})")


def main() -> int:
    if platform.system() != "Darwin":
        print("ERROR    this check needs a Mac")
        return 1
    with tempfile.TemporaryDirectory() as scratch:
        status = download_and_install_bundled(Path(scratch) / "ffmpeg")
        try:
            if status.status != "ready":
                raise CheckFailed(f"the install failed: {status.error}")
            check_native(status.path)
            check_presets(status.path, Path(scratch))
        except (CheckFailed, OSError, subprocess.TimeoutExpired) as exc:
            print(f"ERROR    {exc}")
            return 1
    print("The pinned FFmpeg is native here and makes every video preset.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

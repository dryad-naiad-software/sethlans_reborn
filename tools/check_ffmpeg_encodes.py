# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Check that an FFmpeg program makes a readable video with every preset (#835, #836).

    python tools/check_ffmpeg_encodes.py <ffmpeg program>

Encodes a few small PNG frames with every preset the manager offers, with
the manager's own commands, then reads each video back and counts its
frames. Needs ``manager/requirements.txt``. Works in a scratch folder.

Exit 0 when every preset works, else 1 with the reason.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
for _entry in (str(REPO_ROOT / "manager"), str(REPO_ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from PIL import Image  # noqa: E402

from workers.constants_video import VIDEO_PRESETS  # noqa: E402
from workers.video_ffmpeg import build_ffmpeg_command, build_probe_command  # noqa: E402

FRAMES = 3
RUN_TIMEOUT_S = 120


class EncodeFailed(Exception):
    """This FFmpeg does not make every video the manager offers."""


def _run(cmd: list[str]) -> str:
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=RUN_TIMEOUT_S)
    if result.returncode != 0:
        raise EncodeFailed(f"{Path(cmd[0]).name} exited {result.returncode}: {result.stderr[-2000:]}")
    return result.stdout


def frame_problems(preset: str, listing: str) -> list[str]:
    """The packet ``listing`` (``framecrc``) of a preset's video holds every frame."""
    packets = [line for line in listing.splitlines() if line and not line.startswith("#")]
    return [] if len(packets) == FRAMES else [f"{preset}: {len(packets)} frames in the video, expected {FRAMES}"]


def check_presets(binary: str, folder: Path) -> None:
    """Encode a few frames with every preset, with the manager's own commands."""
    for number in range(1, FRAMES + 1):
        Image.new("RGB", (64, 48), (number * 60, 40, 90)).save(folder / f"f_{number:04d}.png")
    for name, preset in VIDEO_PRESETS.items():
        video = str(folder / f"{name}.{preset['container']}")
        encode = build_ffmpeg_command(str(folder / "f_%04d.png"), video, {**preset, "framerate": 24})
        _run([binary, *encode[1:]])
        problems = frame_problems(name, _run([binary, *build_probe_command(video)[1:]]))
        if problems:
            raise EncodeFailed("; ".join(problems))
        print(f"OK       {name} ({preset['codec']})")


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("Usage: python tools/check_ffmpeg_encodes.py <ffmpeg program>")
        return 2
    try:
        with tempfile.TemporaryDirectory() as scratch:
            check_presets(str(Path(argv[0]).resolve()), Path(scratch))
    except (EncodeFailed, OSError, subprocess.TimeoutExpired) as exc:
        print(f"ERROR    {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

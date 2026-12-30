# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
The project the real Unreal E2E renders, and what is expected of it.

The proof-of-concept project (an Unreal sample project) unless
``SETHLANS_UNREAL_E2E_PROJECT`` names a JSON file with other values. Such a
file holds an object with the keys of ``POC``; a key it leaves out keeps the
value of ``POC``, an unknown key is an error, so a typing mistake never
renders the wrong thing. ``overlay`` may be ``null``: a project that needs no
fixes. Another project is needed where the proof of concept cannot run, for
example on a graphics driver that one of its shots hangs, or where a small
project answers the question in less time.
"""

import json
import os
from pathlib import Path

PROJECT_ENV = "SETHLANS_UNREAL_E2E_PROJECT"

POC = {
    "name": "ACOMAnimationSample",
    "archive": "incoming/ACOMAnimationSample.zip",
    "uproject": "ACOMAnimationSample/ACOMAnimationSample.uproject",
    "overlay": "project-fixes",
    "cvars": {
        "Constraints.NewEvaluation": "1",
        "r.Streaming.PoolSize": "9000",
        "r.RayTracing.ResidentGeometryMemoryPoolSizeInMB": "2048",
    },
    "render_settings": {
        "unreal.map": "/Game/AnimationSample/Episodes/02_intro_beta/Intro_Beta_Master_lvl",
        "unreal.sequence": "/Game/AnimationSample/Episodes/02_intro_beta/Intro_Beta_Edit",
        "unreal.preset": "/Game/AnimationSample/Presets/MRG_Beta_Edit_HD",
        "unreal.output_format": "PNG",
    },
    "frame": 1000,
    "output_size": [1920, 1080],
    # Below this the pilot's peak is a broken measurement; the upper bound is
    # the measured card's own memory (``peak_upper_bound_mb``).
    "min_pilot_peak_mb": 6000,

    # Sequence E2E. The PoC sequence runs at 24/1, frames 0-1928, 23
    # shot-track shots; the two chosen shots are adjacent. With piece_seconds
    # 5 (T = 120, limit 180) and the default 1 s lead-in (24 frames) the
    # planner gives three pieces: the 212-frame shot splits in two (a boundary
    # inside a shot) and the 134-frame shot is the third (a boundary at a
    # cut). Every piece starts above frame 0, so each has a lead-in.
    "sequence_frames": [0, 1928],
    "sequence_rate": [24, 1],
    "sequence_shot_count": 23,
    "sequence_shots": {"02_010_0055_Seq": [518, 730], "02_010_0060_Seq": [730, 864]},  # end exclusive
    "piece_seconds": 5,
    "lead_in_ms": 1000,
    "sequence_pieces": [[518, 623, 24], [624, 729, 24], [730, 863, 24]],  # start, end inclusive, lead-in
    "sequence_audio": [518, 863, 24],  # rendered from r0 = 518 - 24 (FR-SP-5)
    # First frames of the chosen shots and of shot 02_010_0052 (448-518), which
    # the first piece's lead-in and the audio lead-in reach into.
    "sequence_pilot_frames": [448, 518, 730],
    "sequence_size": [640, 360],
    # On this sequence and preset the sound comes 4,582 samples at 48 kHz after
    # the picture, the delay of Unreal's mixer (AC-50 tolerance; #834).
    "sound_offset_samples": -4582,
}


def load(environ=None):
    """The project's values: ``POC``, with those of the file ``PROJECT_ENV`` names on top."""
    path = (os.environ if environ is None else environ).get(PROJECT_ENV, "").strip()
    if not path:
        return dict(POC)
    values = json.loads(Path(path).read_text(encoding="utf-8"))
    unknown = sorted(set(values) - set(POC))
    if unknown:
        raise ValueError(f"{PROJECT_ENV}: {path} has unknown keys: {unknown}")
    return {**POC, **values}

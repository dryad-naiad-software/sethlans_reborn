# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Constants and gating of the real Unreal E2E (Unreal foundation FR-T-8).

The E2E is opt-in (``SETHLANS_UNREAL_E2E=1``) and also needs a system the
worker renders Unreal on (``system_gate``), the Sethlans share root in
``SETHLANS_UNREAL_E2E_SHARE``, a graphics card, a supported UE 5.8.4 install
and the project's archive on that share.
``unreal_skip_reason`` checks them in that order, so a CI runner (not
opted in) stops at the first check without importing worker code,
probing the graphics cards or touching the network.

Required when opted in: ``SETHLANS_UNREAL_E2E_SHARE`` (the share root,
for example ``\\\\fileserver\\projects\\unreal``); away from Windows also
``SETHLANS_UNREAL_SHARE_FOLDER``, the local folder that stands for it (the
worker's own setting). Optional overrides:
``SETHLANS_UNREAL_E2E_CACHE_DIR`` (the worker's Unreal cache, a new
space-free dir used only by this test),
``SETHLANS_UNREAL_E2E_ARCHIVE_SHA256`` (skips hashing the 3.7 GB archive) and
``SETHLANS_UNREAL_E2E_PROJECT`` (another project, ``unreal_e2e_project``).
"""

import os
import tempfile

from tests.e2e import unreal_e2e_project, unreal_e2e_system

OPT_IN_ENV = "SETHLANS_UNREAL_E2E"
SHARE_ENV = "SETHLANS_UNREAL_E2E_SHARE"
SHARE_FOLDER_ENV = unreal_e2e_system.SHARE_FOLDER_ENV
CACHE_DIR_ENV = "SETHLANS_UNREAL_E2E_CACHE_DIR"
ARCHIVE_SHA256_ENV = "SETHLANS_UNREAL_E2E_ARCHIVE_SHA256"

# No built-in default: the share comes only from the environment.
SHARE = os.environ.get(SHARE_ENV, "").strip()
# Never an artist's cache or a spike/smoke dir. The worker's cache-dir
# check needs a space-free path with no 8.3 short name (``~``), so the
# temp dir is resolved to its long form; set CACHE_DIR_ENV when it still
# has a space.
DEFAULT_CACHE_DIR = os.path.join(os.path.realpath(tempfile.gettempdir()), "sethlans-uecache-e2e")

ENGINE_BUILD = "5.8.4-58902052"

# The project and what is expected of it: values and reasons in ``unreal_e2e_project``.
PROJECT = unreal_e2e_project.load()
PROJECT_NAME = PROJECT["name"]
ARCHIVE_RELPATH = PROJECT["archive"]
UPROJECT_RELPATH = PROJECT["uproject"]
OVERLAY_RELPATH = PROJECT["overlay"]  # None: no overlay
CVAR_OVERRIDES = PROJECT["cvars"]
RENDER_SETTINGS = PROJECT["render_settings"]
FRAME = PROJECT["frame"]
OUTPUT_SIZE = tuple(PROJECT["output_size"])
MIN_PILOT_PEAK_MB = PROJECT["min_pilot_peak_mb"]

SEQUENCE_FRAMES = tuple(PROJECT["sequence_frames"])
SEQUENCE_RATE = tuple(PROJECT["sequence_rate"])
SEQUENCE_SHOT_COUNT = PROJECT["sequence_shot_count"]
SEQUENCE_SHOTS = {name: tuple(bounds) for name, bounds in PROJECT["sequence_shots"].items()}
PIECE_SECONDS = PROJECT["piece_seconds"]
LEAD_IN_MS = PROJECT["lead_in_ms"]
SEQUENCE_PIECES = [tuple(piece) for piece in PROJECT["sequence_pieces"]]
SEQUENCE_AUDIO = tuple(PROJECT["sequence_audio"])
SEQUENCE_PILOT_FRAMES = PROJECT["sequence_pilot_frames"]
SEQUENCE_SIZE = tuple(PROJECT["sequence_size"])
SEQUENCE_VIDEO = {"preset": "web_h264"}
SOUND_OFFSET_SAMPLES = PROJECT["sound_offset_samples"]
SOUND_OFFSET_TOLERANCE = 32
# FR-SA-5: the run's .wav is within 256 samples of its frames' length.
WAV_LENGTH_TOLERANCE = 256


def peak_upper_bound_mb(gpus, gpu_name, gpu_total_mb):
    """The measured card's total memory in MB, or ``None`` when unknown.

    ``gpus`` is the worker's heartbeat ``gpu_memory.gpus`` list; the card is
    the entry named ``gpu_name`` (the measurement's card). Cards with that
    name but different totals are ambiguous, so the measurement's own
    ``gpu_total_mb`` is used then, and when no entry matches.
    """
    totals = {
        gpu.get("total_mb") for gpu in gpus or []
        if gpu.get("name") == gpu_name and gpu.get("total_mb")
    }
    return totals.pop() if len(totals) == 1 else gpu_total_mb


def archive_on_share():
    """The archive's full path on the share (only ever read)."""
    return unreal_e2e_system.share_file(SHARE, ARCHIVE_RELPATH)


def _opted_in():
    return os.environ.get(OPT_IN_ENV, "").strip().lower() in ("1", "true")


def _closed_reason():
    # Imported lazily: only an opted-in node gets this far.
    from sethlans_worker_agent.unreal_executor import system_gate
    return system_gate.closed_reason()


def _graphics_card_present():
    # Imported lazily: only an opted-in node gets this far. The
    # worker's own vendor-neutral probe; None means the probe failed.
    from sethlans_worker_agent.cards.os_probe import probe
    cards = probe()
    return bool(cards) and any(card.key for card in cards)


def _engine_installed():
    # Imported lazily: only an opted-in node gets this far.
    from sethlans_worker_agent.unreal_executor.detection import detect_engines
    installs = detect_engines(
        engine_paths=os.environ.get("SETHLANS_UNREAL_ENGINE_PATHS", ""),
    )
    return any(i.supported and i.build == ENGINE_BUILD for i in installs)


def unreal_skip_reason():
    """Why the real Unreal E2E cannot run here, or ``None``."""
    if not _opted_in():
        return f"real Unreal E2E is opt-in: set {OPT_IN_ENV}=1"
    closed = _closed_reason()
    if closed:
        return closed
    if not SHARE:
        return f"no Sethlans share: set {SHARE_ENV} to the share root"
    if not unreal_e2e_system.is_windows() and not os.environ.get(SHARE_FOLDER_ENV, "").strip():
        return f"no folder for the Sethlans share: set {SHARE_FOLDER_ENV}"
    if not _graphics_card_present():
        return "no graphics card found"
    if not _engine_installed():
        return f"Unreal Engine {ENGINE_BUILD} is not installed"
    if not archive_on_share().is_file():
        return f"the project's archive is not reachable: {archive_on_share()}"
    return None

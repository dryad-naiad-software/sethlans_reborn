# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Per-job queue prep: the params file and the result check (Unreal
foundation FR-UE-8, FR-UE-7 "prep-result return path", FR-UE-25 prep).

``write_params`` writes ``params.json`` (atomic replace) from validated
``JobParams`` only; no job value is ever interpolated into Python source
(UE scripts read this file through ``SETHLANS_UE_JOB_PARAMS``). A pilot with
a draft (``unreal.draft``, the draft is part
of the key it measures) gets the ``draft`` and ``draft_cvars`` a piece gets
(``sent_draft_cvars``), so the prep's existing edit step (``edits.apply``,
run on every duplicate) lowers the same settings the draft's pieces lower.

``read_result`` reads the prep result, which a UE process running project
code wrote, so it is **untrusted** (Sec M4):

* ``queue_asset`` matches ``OBJECT_PATH_RE`` and starts with
  ``package_root + "/"``; ``preset_kind`` is ``graph`` or ``legacy``;
  ``playback_range`` is two ints; ``camera_cut_starts`` ints;
* ``error`` and every ``warnings[]`` string is truncated to 2 KiB with
  control characters stripped;
* a pilot's ``pilot_frames`` are ints inside ``playback_range``, strictly
  increasing, 1-256 entries and as many as the queue's jobs.

A violation raises ``PrepError("Prep pass returned an invalid result
(<field>).")``; ``ok: false`` raises ``PrepError`` with the sanitized error.

``game_overrides`` and ``texture_streaming`` (what the render runs with,
GPU memory reader FR-GC-4) are only shown, never acted on: a word
outside ``GAME_OVERRIDES`` / ``TEXTURE_STREAMING``, or none, is
``unknown`` and never fails the job. The words live once, in
``shared.unreal.render_context``, which the manager uses too.

``streaming_possible`` (#732): whether a second test with texture streaming
switched on could change how the preset renders. A pilot reports it with its
result, a render with its memory report (#787). The script answers for the
preset, never for a job that streams already; ``read_result`` keeps the answer
only when the project's console variables do not switch streaming off. Without a
plain answer it is no for a pilot and ``None``, not known, for a render.
"""
import json
import os
import re
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from shared.unreal import render_context, validation
from sethlans_worker_agent.unreal_executor import texture_streaming
from sethlans_worker_agent.unreal_executor.outcomes import MACHINE, PROJECT

SCHEMA = 1
PACKAGE_ROOT = '/Game/_SethlansFarm/Job{job_id}'
FILE_NAME_FORMAT = 'sethlans_{job_id}.{{frame_number}}'
MAX_RESULT_BYTES = 1024 * 1024
MAX_TEXT = 2048
MAX_LIST = 4096
PILOT_MAX_FRAMES = 256
_CONTROL = re.compile(r'[\x00-\x1f\x7f]')
_OBJECT_PATH = re.compile(validation.OBJECT_PATH_RE, re.ASCII)
GAME_OVERRIDES = render_context.GAME_OVERRIDES_VALUES
TEXTURE_STREAMING = render_context.TEXTURE_STREAMING_VALUES
UNKNOWN = render_context.UNKNOWN
IMPLICIT_WARNING = ("The preset has no Game Overrides setting; Movie Render Queue then renders with texture streaming "
                    "off, which needs more GPU memory than streaming on. To choose, add a Game Overrides setting to "
                    "the preset and set its Texture Streaming.")


class PrepError(Exception):
    """The prep pass failed or returned an invalid result; ``str`` is the job's error message.

    ``kind`` (RT-12) is ``MACHINE`` unless the failure is the project's own."""

    def __init__(self, message: str, kind: str = MACHINE):
        super().__init__(message)
        self.kind = kind


def invalid(field_name: str) -> PrepError:
    return PrepError(f"Prep pass returned an invalid result ({field_name}).", PROJECT)


def sanitize(text, limit: int = MAX_TEXT) -> str:
    return _CONTROL.sub('', str(text))[:limit]


def package_root(job_id: int) -> str:
    return PACKAGE_ROOT.format(job_id=int(job_id))


def file_name_format(job_id: int) -> str:
    return FILE_NAME_FORMAT.format(job_id=int(job_id))


def write_json(path, data: dict) -> None:
    """Atomic replace of a small JSON file."""
    path = Path(path)
    tmp = path.with_name(f"{path.name}.tmp-{uuid.uuid4().hex[:8]}")
    try:
        with open(tmp, 'w', encoding='utf-8') as handle:
            json.dump(data, handle, indent=1)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def prep_params(params, output_dir: str, result_path: str, scripts_dir: str) -> Dict[str, Any]:
    """``scripts_dir``: the job's own ``scripts\\``, where the prep script loads the facts module from (FR-GC-3)."""
    data = {'schema': SCHEMA, 'job_id': params.job_id,
            'mode': 'prepare_pilot' if params.is_pilot else 'prepare',
            'map': params.map, 'sequence': params.sequence, 'preset': params.preset,
            'output_format': params.output_format, 'output_dir': str(output_dir),
            'file_name_format': file_name_format(params.job_id), 'package_root': package_root(params.job_id),
            'result_path': str(result_path), 'cvar_names': [name for name, _value in params.merged],
            'max_pilot_frames': PILOT_MAX_FRAMES, 'scripts_dir': str(scripts_dir)}
    if not params.is_pilot:
        data['frame'] = params.frame
    seq = getattr(params, 'seq', None)  # sequence rendering: an output size and a sequence pilot's frames
    if seq is not None and seq.resolution:
        data['resolution'] = list(seq.resolution)
    if seq is not None and seq.pilot_frames and params.is_pilot:
        data['pilot_frames'] = list(seq.pilot_frames)
    if seq is not None and seq.draft and params.is_pilot:  # a draft pilot measures the draft
        data.update(draft=dict(seq.draft), draft_cvars=[name for name, _value in sent_draft_cvars(params)])
    return data


def sent_draft_cvars(params) -> Tuple[Tuple[str, str], ...]:
    """The draft CVars the merged list really sends (one a lower tier already beats is not sent)."""
    merged = {name.casefold(): value for name, value in params.merged}
    return tuple((name, value) for name, value in params.seq.draft_cvars if merged.get(name.casefold()) == value)


@dataclass(frozen=True)
class PrepResult:
    queue_asset: str
    preset_kind: str
    playback_range: Tuple[int, int]
    camera_cut_starts: Tuple[int, ...]
    effective_cvars: Dict[str, Any]
    warnings: Tuple[str, ...] = ()
    pilot_frames: Tuple[int, ...] = ()
    queue_jobs: int = 1
    scalability: int = 4
    game_overrides: str = UNKNOWN
    texture_streaming: str = UNKNOWN
    streaming_possible: Optional[bool] = False  # None: a render's prep did not answer (#732, #787)
    extra: Dict[str, Any] = field(default_factory=dict)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def load(path) -> Optional[dict]:
    """The parsed result, or None when missing, oversized or unparseable."""
    try:
        if os.stat(path).st_size > MAX_RESULT_BYTES:
            return None
        with open(path, 'r', encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def result_ok(path) -> bool:
    """The prep phase's success marker: the result file parses with ``ok: true``."""
    data = load(path)
    return bool(data and data.get('ok') is True)


def _ints(data: dict, key: str, required: bool = True) -> Tuple[int, ...]:
    raw = data.get(key, None if required else [])
    if not isinstance(raw, list) or len(raw) > MAX_LIST or not all(_is_int(item) for item in raw):
        raise invalid(key)
    return tuple(raw)


def _check_pilot(data: dict, playback: Tuple[int, int], sequence: str) -> Tuple[Tuple[int, ...], int]:
    raw = data.get('pilot_frames')
    if isinstance(raw, list) and all(_is_int(f) for f in raw) and any(f < 0 for f in raw):
        raise PrepError("Pilot render failed: sequences with shots before frame 0 are not supported in phase 1.")
    frames = _ints(data, 'pilot_frames')
    if not frames:
        raise PrepError(f"No camera cut found in {sequence}; cannot measure.")
    if len(frames) > PILOT_MAX_FRAMES:
        raise PrepError(f"Sequence has {len(frames)} shots; the pilot supports at most {PILOT_MAX_FRAMES}.")
    jobs = data.get('queue_jobs')
    inside = all(playback[0] <= f < playback[1] for f in frames)
    increasing = all(a < b for a, b in zip(frames, frames[1:]))
    if not inside or not increasing or not _is_int(jobs) or jobs != len(frames):
        raise invalid('pilot_frames')
    return frames, jobs


def allowed_word(value, allowed: Tuple[str, ...]) -> str:
    """FR-GC-4: ``value`` when it is one of the ``allowed`` words, else ``unknown`` (never an error)."""
    return value if isinstance(value, str) and value in allowed else UNKNOWN


def _warnings(data: dict) -> Tuple[str, ...]:
    raw = data.get('warnings', [])
    if not isinstance(raw, list):
        raise invalid('warnings')
    return tuple(sanitize(item) for item in raw[:64])


def parse_result(data: Optional[dict], root: str, pilot: bool, sequence: str) -> PrepResult:
    if data is None:
        raise PrepError("Prep pass wrote no readable result.")
    if data.get('ok') is not True:
        message = sanitize(data.get('error') or 'Prep pass failed without an error message.')
        raise PrepError(message, PROJECT if data.get('kind') == PROJECT else MACHINE)
    queue = data.get('queue_asset')
    if not isinstance(queue, str) or len(queue) > validation.OBJECT_PATH_MAX or not _OBJECT_PATH.fullmatch(queue) \
            or not queue.startswith(root + '/'):
        raise invalid('queue_asset')
    if data.get('preset_kind') not in ('graph', 'legacy'):
        raise invalid('preset_kind')
    playback = data.get('playback_range')
    if not isinstance(playback, list) or len(playback) != 2 or not all(_is_int(v) for v in playback):
        raise invalid('playback_range')
    effective = data.get('effective_cvars', {})
    if not isinstance(effective, dict):
        raise invalid('effective_cvars')
    scalability = data.get('scalability', 4)
    if not _is_int(scalability) or not 0 <= scalability <= 4:
        raise invalid('scalability')
    frames, jobs = _check_pilot(data, tuple(playback), sequence) if pilot else ((), 1)
    return PrepResult(queue_asset=queue, preset_kind=data['preset_kind'], playback_range=tuple(playback),
                      camera_cut_starts=_ints(data, 'camera_cut_starts', required=False),
                      effective_cvars=effective, warnings=_warnings(data), pilot_frames=frames, queue_jobs=jobs,
                      scalability=scalability,
                      game_overrides=allowed_word(data.get('game_overrides'), GAME_OVERRIDES),
                      texture_streaming=allowed_word(data.get('texture_streaming'), TEXTURE_STREAMING))


def _streaming_possible(data: dict, params) -> Optional[bool]:
    if (params.is_pilot and params.seq.force_streaming) or texture_streaming.project_off(params.merged):
        return False
    answer = data.get('streaming_possible')
    if isinstance(answer, bool):
        return answer
    return False if params.is_pilot else None


def read_result(path, params) -> PrepResult:
    data = load(path)
    prep = parse_result(data, package_root(params.job_id), params.is_pilot, params.sequence)
    prep = replace(prep, streaming_possible=_streaming_possible(data, params))
    asked = getattr(getattr(params, 'seq', None), 'pilot_frames', ())
    if params.is_pilot and asked and prep.pilot_frames != tuple(asked):
        raise invalid('pilot_frames')  # a sequence pilot renders exactly the manager's frames (FR-SR-1)
    return prep


def warmup_params(params, prep: PrepResult, result_path: str, step_frames: int, step_seconds: int,
                  hold_seconds: int, frames: Optional[List[int]] = None,
                  max_fps: Optional[int] = None, cuts: Optional[Sequence[int]] = None, *, time_limit_s: int) -> Dict[str, Any]:
    """``frames``: a piece's visits, then the only ones (``only_frames``, FR-SW-6, no stride, no other cut);
    default the pilot's frames or the job's one frame, visited with the stride and ``cuts`` (default every cut
    start; ``warm_ranges.steps`` gives more inside long shots, #912, and fewer for very many shots, #806).
    ``max_fps``: the frame rate limit (``warmup_frame_limit``), named only on a system that has one.
    ``time_limit_s``: when the worker ends the warm-up; the script leaves out work that would not fit (#820)."""
    only = frames is not None
    frames = frames if only else (list(prep.pilot_frames) if params.is_pilot else [params.frame])
    return {'schema': SCHEMA, 'job_id': params.job_id, 'mode': 'warmup', 'map': params.map,
            'sequence': params.sequence, 'frames': list(frames),
            'camera_cut_starts': list(prep.camera_cut_starts if cuts is None else cuts),
            'step_frames': int(step_frames), 'step_seconds': int(step_seconds), 'hold_seconds': int(hold_seconds),
            'time_limit_s': int(time_limit_s), 'scalability': prep.scalability, 'result_path': str(result_path),
            'only_frames': only,
            **({} if max_fps is None else {'max_fps': int(max_fps)})}

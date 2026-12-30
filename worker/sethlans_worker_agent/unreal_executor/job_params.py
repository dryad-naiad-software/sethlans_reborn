# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Validation of an Unreal job's poll payload (Unreal foundation FR-UE-1
check 2; Sec M4).

``validate_job_data(job_data)`` runs **before any share access** and
returns a frozen, typed ``JobParams``; the executor uses only that object
afterwards, never the raw dict. It raises ``JobDataError`` naming the
offending field. Checks:

* ``id`` is an ``int > 0``; ``renderer == 'UNREAL'``;
* ``asset.source_type == 'shared_project'``; ``asset.uproject_path`` passes
  FR-MU-7; ``archive_path``/``overlay_path`` pass FR-MU-15 and equal their
  normalized forms; ``archive_sha256`` (and ``overlay_sha256`` with an
  overlay) passes ``validate_sha256``;
* ``render_settings`` holds the FR-MU-10 keys (map, sequence and preset
  required, output format optional) with valid object paths, plus only the
  sequence keys the job may carry (``job_params_sequence``); the output
  format is ``PNG``, or ``EXR`` for a sequence piece;
* ``start_frame == end_frame``, ints in range (standalone render jobs; a
  pilot's frames come from the prep, FR-UE-25; a sequence piece has a frame
  range and a lead-in, ``job_params_sequence``);
* ``engine_build`` matches ``BUILD_RE`` and is supported;
* ``unreal_kind`` is ``'render'`` (also when missing), ``'pilot'`` or a
  sequence kind (``job_params_sequence``: ``'shots'``, ``'audio'``);
* ``unreal_machine_results`` (per-machine memory test FR-MT-G-1,
  ``machine_results.parse``): this worker's results per card kind, a list
  for a render or audio job, null or empty for a pilot or ``shots`` job; a
  pilot carries its card kind in ``render_settings`` instead
  (``job_params_sequence``);
* ``asset.project_details.unreal_cvar_overrides`` passes ``validate_cvars``.

The merged CVar list (FR-UE-5) is computed here once, so every later use
(gate, command line, marker hash, pilot report) sees the same list; an
audio job's farm tier also holds ``farm_defaults.AUDIO_CVARS`` (FR-SA-4), its
critical tier how MRG begins and ends the sound, by the lead-in (#834).
"""
import dataclasses
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from sethlans_worker_agent.unreal_executor import cvars, machine_results
from sethlans_worker_agent.unreal_executor import job_params_sequence as sequence
from shared.unreal import builds, validation
from shared.unreal.share_paths import validate_share_relpath
from shared.unreal.unc import UncPath

MAP, SEQUENCE, PRESET, OUTPUT_FORMAT = 'unreal.map', 'unreal.sequence', 'unreal.preset', 'unreal.output_format'
REQUIRED_SETTINGS = (MAP, SEQUENCE, PRESET)
ALLOWED_SETTINGS = frozenset(REQUIRED_SETTINGS + (OUTPUT_FORMAT,)) | sequence.EXTRA_KEYS
FRAME_MIN, FRAME_MAX = -10_000_000, 10_000_000
KINDS = ('render', 'pilot') + sequence.KINDS


class JobDataError(ValueError):
    """The poll payload of an Unreal job fails a FR-UE-1 check 2 rule."""

    def __init__(self, field: str, reason: str):
        self.field = field
        super().__init__(f"{field}: {reason}")


@dataclass(frozen=True)
class JobParams:
    job_id: int
    kind: str
    engine_build: str
    map: str
    sequence: str
    preset: str
    output_format: str
    frame: Optional[int]
    archive_path: str
    archive_sha256: str
    overlay_path: str
    overlay_sha256: str
    uproject_path: str
    cvar_overrides: Tuple[Tuple[str, str], ...]
    merged: Tuple[Tuple[str, str], ...]
    share_root: Optional[UncPath] = None
    seq: sequence.SequenceSettings = sequence.NONE
    machine_results: Tuple[machine_results.MachineResult, ...] = ()  # FR-MT-G-1: per card kind (render, audio)
    asset_id: Optional[int] = None  # only to name a refused project to the manager (refused_projects); None: unknown
    project_id: str = ''  # the project itself, over all its uploads (card faults); '': unknown

    @property
    def is_pilot(self) -> bool:
        return self.kind == 'pilot'

    @property
    def is_shots(self) -> bool:
        return self.kind == sequence.SHOTS

    @property
    def is_piece(self) -> bool:
        return self.seq.piece is not None

    @property
    def is_audio(self) -> bool:
        return self.kind == sequence.AUDIO

    @property
    def audio(self) -> Optional[sequence.Piece]:
        return self.seq.audio

    @property
    def piece(self) -> Optional[sequence.Piece]:
        return self.seq.piece

    @property
    def card_kind(self) -> str:
        """A pilot's card kind (``unreal.card_kind``); '' for any other job."""
        return self.seq.card_kind

    @property
    def merged_dict(self) -> Dict[str, str]:
        return dict(self.merged)

    def with_share_root(self, root: UncPath) -> 'JobParams':
        return dataclasses.replace(self, share_root=root)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require(condition: bool, field: str, reason: str) -> None:
    if not condition:
        raise JobDataError(field, reason)


def _checked(field: str, fn, value):
    try:
        return fn(value)
    except (ValueError, TypeError) as exc:
        raise JobDataError(field, str(exc)) from None


def _settings(raw) -> Tuple[str, str, str, str]:
    """The base keys; the output format and the sequence keys are checked per job by ``job_params_sequence``."""
    _require(isinstance(raw, dict), 'render_settings', 'must be an object')
    unknown = sorted(set(raw) - ALLOWED_SETTINGS)
    _require(not unknown, 'render_settings', f"unknown keys {unknown}")
    values = []
    for key in REQUIRED_SETTINGS:
        _require(key in raw, 'render_settings', f"'{key}' is required")
        values.append(_checked(f'render_settings.{key}', validation.validate_object_path, raw[key]))
    return values[0], values[1], values[2], raw.get(OUTPUT_FORMAT, 'PNG')


def _relpath(field: str, value, kind: str, suffix=None) -> str:
    _require(isinstance(value, str), field, 'must be a string')
    normalized = _checked(field, lambda v: validate_share_relpath(v, kind=kind, suffix=suffix), value)
    _require(normalized == value, field, 'is not in normalized form')
    return value


def _asset(asset) -> Dict[str, str]:
    _require(isinstance(asset, dict), 'asset', 'must be an object')
    _require(asset.get('source_type') == 'shared_project', 'asset.source_type', "must be 'shared_project'")
    out = {'uproject_path': _checked('asset.uproject_path', validation.validate_uproject_relpath,
                                     asset.get('uproject_path')),
           'archive_path': _relpath('asset.archive_path', asset.get('archive_path'), 'file', '.zip'),
           'archive_sha256': _checked('asset.archive_sha256', validation.validate_sha256, asset.get('archive_sha256')),
           'overlay_path': '', 'overlay_sha256': ''}
    overlay = asset.get('overlay_path')
    if overlay not in (None, ''):
        out['overlay_path'] = _relpath('asset.overlay_path', overlay, 'dir')
        out['overlay_sha256'] = _checked('asset.overlay_sha256', validation.validate_sha256,
                                         asset.get('overlay_sha256'))
    return out


def _asset_id(asset) -> Optional[int]:
    value = asset.get('id')
    return value if _is_int(value) and value > 0 else None


def _project_id(asset) -> str:
    value = asset['project_details'].get('id')  # checked by ``_overrides``
    return value if isinstance(value, str) else ''


def _overrides(asset) -> Tuple[Tuple[str, str], ...]:
    project = asset.get('project_details')
    _require(isinstance(project, dict), 'asset.project_details', 'must be an object')
    raw = project.get('unreal_cvar_overrides')
    raw = {} if raw is None else raw
    checked = _checked('asset.project_details.unreal_cvar_overrides', validation.validate_cvars, raw)
    return tuple(checked.items())


def _frame(job_data) -> int:
    start, end = job_data.get('start_frame'), job_data.get('end_frame')
    _require(_is_int(start) and _is_int(end), 'start_frame', 'start and end frames must be integers')
    _require(start == end, 'end_frame', 'must equal start_frame (single frame)')
    _require(FRAME_MIN <= start <= FRAME_MAX, 'start_frame', 'out of range')
    return start


def _kind(job_data) -> str:
    kind = job_data.get('unreal_kind') or 'render'
    _require(kind in KINDS, 'unreal_kind', f"must be one of {', '.join(KINDS)}")
    if kind in sequence.KINDS:
        sequence.check(kind, job_data, _require)
    return kind


def _machine_results(kind: str, job_data) -> Tuple[machine_results.MachineResult, ...]:
    raw = job_data.get(machine_results.FIELD)
    return _checked(machine_results.FIELD, lambda value: machine_results.parse(kind, value), raw)


def validate_job_data(job_data: dict) -> JobParams:
    """FR-UE-1 check 2; raises ``JobDataError``."""
    _require(isinstance(job_data, dict), 'job', 'must be an object')
    job_id = job_data.get('id')
    _require(_is_int(job_id) and job_id > 0, 'id', 'must be an integer > 0')
    _require(job_data.get('renderer') == 'UNREAL', 'renderer', "must be 'UNREAL'")
    asset_raw = job_data.get('asset')
    asset = _asset(asset_raw)
    map_path, sequence_path, preset, output = _settings(job_data.get('render_settings'))
    build = job_data.get('engine_build')
    _require(isinstance(build, str) and _checked('engine_build', builds.parse_build, build) is not None,
             'engine_build', 'invalid')
    _require(builds.is_supported(build), 'engine_build', 'not a supported build')
    kind = _kind(job_data)
    results = _machine_results(kind, job_data)
    seq = sequence.settings(kind, job_data, job_data['render_settings'], output, _require)
    # A pilot's frames come from the prep (or the manager's list); shots render none; a piece has a range.
    frame = _frame(job_data) if kind == 'render' and seq.piece is None else None
    overrides, audio = _overrides(asset_raw), kind == sequence.AUDIO
    try:
        critical = cvars.critical_tier(seq.audio.lead if audio else None)
        merged = tuple(cvars.merge(farm=cvars.farm_tier(audio), overrides=dict(overrides), critical=critical,
                                   draft=dict(seq.draft_cvars)))
    except ValueError as exc:
        raise JobDataError('asset.project_details.unreal_cvar_overrides', str(exc)) from None
    return JobParams(job_id=job_id, kind=kind, engine_build=build, map=map_path, sequence=sequence_path,
                     preset=preset, output_format=output, frame=frame, cvar_overrides=overrides, merged=merged,
                     seq=seq, machine_results=results, asset_id=_asset_id(asset_raw),
                     project_id=_project_id(asset_raw), **asset)

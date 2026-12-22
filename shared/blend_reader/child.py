# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene reader's child-process side (Blender scenes SC-RD-2, SC-RD-10).

stdin carries one JSON request ``{"path", "kind", "blend_path"}``, with an
optional ``"project_version"`` for the version warning (SC-RD-8). ``kind``
is ``"blend"`` or ``"zip"``. stdout receives exactly one JSON object (see
``reply``). Exit codes: ``EXIT_OK`` after a reply with the scene,
``EXIT_FAILED`` after an ``{"error": ...}`` reply, and ``EXIT_OUT_OF_MEMORY``
when the read ran out of memory: ``main`` then leaves with ``os._exit``
and writes nothing more. The parent (the manager) applies the time,
memory and output limits; this module imports no Django.

Before it reads stdin, ``main`` sets the child's own limits (SC-RD-2): on
POSIX ``RLIMIT_AS`` of 2 GiB (lowered to the hard limit when that is
lower), so a runaway allocation raises ``MemoryError``; on Linux (Docker
included) ``oom_score_adj`` 1000, so the OOM killer picks the child first.
On Linux neither is optional: when one cannot be set the child reads
nothing, replies ``{"error": ...}`` and exits ``EXIT_FAILED``. macOS may
refuse ``RLIMIT_AS`` (security review M2): the child then reads without
it, and the manager's resident-memory watch and 120 s limit still apply.

On Windows the parent puts the child in a Job Object with a per-process
memory limit (``shared.win_job``), and only then writes the request. So
the child checks that limit after the request has arrived, not at start
(security review M1, ``shared.win_job_check``): without it in force the
child reads nothing, replies ``{"error": ...}`` and exits ``EXIT_FAILED``.
"""
import io
import json
import os
import sys
import time
from typing import Callable

from shared.archive_rules.errors import ArchiveError
from shared.blend_reader.errors import BlendReadError
from shared.blend_reader.limits import JOB_MEMORY_LIMIT, Deadline, ReaderLimits
from shared.blend_reader.read import read_blend_file, read_zip_entry
from shared.blend_reader.reply import build_reply, error_reply
from shared.blend_reader.outside import outside_files
from shared.blend_reader.resolve import resolve_external
from shared.blend_reader.scene_warnings import ReadNotes, scene_warnings

EXIT_OK = 0
EXIT_FAILED = 2
EXIT_OUT_OF_MEMORY = 3
MAX_REQUEST = 64 * 1024
KINDS = ('blend', 'zip')
_REQUIRED = frozenset({'path', 'kind', 'blend_path'})
_OPTIONAL = frozenset({'project_version'})
ADDRESS_LIMIT = 2 * 1024 ** 3  # RLIMIT_AS, bytes of address space
OOM_SCORE_ADJ = '/proc/self/oom_score_adj'
OOM_FIRST = '1000'
ADDRESS_LIMIT_FAILED = "the reader's memory limit could not be set"
OOM_FIRST_FAILED = "the reader's out-of-memory priority could not be set"


class BadRequest(ValueError):
    """A request this module refuses; its text is ours and holds no path."""


def parse_request(raw: bytes) -> dict:
    """The checked request; ``BadRequest`` names what is wrong."""
    if len(raw) > MAX_REQUEST:
        raise BadRequest("bad request: too long")
    request = json.loads(raw)
    if not isinstance(request, dict) or not _REQUIRED <= request.keys() <= _REQUIRED | _OPTIONAL:
        raise BadRequest("bad request: wrong keys")
    if request['kind'] not in KINDS or not all(isinstance(request[key], str) for key in _REQUIRED):
        raise BadRequest("bad request: wrong values")
    if not isinstance(request.get('project_version'), (str, type(None))):
        raise BadRequest("bad request: wrong project_version")
    return request


def read_scene(request: dict, limits: ReaderLimits = ReaderLimits(),
               clock: Callable[[], float] = time.monotonic) -> dict:
    """The SC-RD-10 reply for a checked request; one deadline covers the whole read."""
    deadline = Deadline(limits.seconds, clock)
    if request['kind'] == 'zip':
        scene = read_zip_entry(request['path'], request['blend_path'], limits, deadline=deadline)
    else:
        scene = read_blend_file(request['path'], limits, deadline=deadline)
    external = resolve_external(scene.paths, scene.entries, request['blend_path'], limits, deadline)
    outside = outside_files(scene.paths, request['blend_path'])
    # UR-SC-3: every path the read could not look at (files dropped by the budget, strips, tiles); a
    # ``partial`` read alone (objects dropped) is not a path problem and does not count
    outside['outside_unchecked'] = scene.dropped_files + scene.unchecked + external['unchecked']
    missing = len(external['missing_files']) + external['missing_more']
    notes = ReadNotes(no_camera=scene.no_camera, partial=scene.partial,
                      unchecked_files=scene.dropped_files + scene.unchecked + external['unchecked'])
    warnings = scene_warnings(scene.values, missing, request.get('project_version'), notes)
    return build_reply(scene.values, {**external, **outside}, warnings)


def run(stdin, stdout, limits: ReaderLimits = ReaderLimits(),
        clock: Callable[[], float] = time.monotonic) -> int:
    """Read one request from ``stdin`` and print its reply; the exit code."""
    try:
        reply, code = read_scene(parse_request(stdin.read(MAX_REQUEST + 1)), limits, clock), EXIT_OK
    except MemoryError:
        raise
    except OSError as exc:  # its text holds the manager's path; the reason alone is enough
        reply, code = error_reply(exc.strerror or type(exc).__name__), EXIT_FAILED
    except (BlendReadError, ArchiveError, BadRequest) as exc:  # texts we wrote
        reply, code = error_reply(str(exc)), EXIT_FAILED
    except Exception as exc:  # never an exception out of the reader (SC-RD-4); its text may hold a path (UR-OW-7)
        reply, code = error_reply(f"unexpected reader error ({type(exc).__name__})"), EXIT_FAILED
    stdout.write(json.dumps(reply))
    stdout.flush()
    return code


def set_address_limit(res) -> None:
    """Set ``RLIMIT_AS`` (soft and hard) to ``ADDRESS_LIMIT``, or to the hard limit when lower."""
    _soft, hard = res.getrlimit(res.RLIMIT_AS)
    limit = ADDRESS_LIMIT if hard == res.RLIM_INFINITY or hard > ADDRESS_LIMIT else hard
    res.setrlimit(res.RLIMIT_AS, (limit, limit))


def put_first_for_oom(path: str = OOM_SCORE_ADJ) -> None:
    """Linux: make this process the OOM killer's first pick (raising it needs no privilege)."""
    with open(path, 'w', encoding='ascii') as handle:
        handle.write(OOM_FIRST)


def _address_limit_reason(system: str, res) -> str | None:
    """Set ``RLIMIT_AS``; ``None``, or the reason it could not be set."""
    try:
        if res is None:
            import resource as res
    except ImportError:
        return ADDRESS_LIMIT_FAILED
    try:
        set_address_limit(res)
    except (OSError, ValueError):
        if system != 'darwin':
            return ADDRESS_LIMIT_FAILED
        # macOS may refuse RLIMIT_AS (security review M2): read on without it; nothing on stdout.
    return None


def apply_limits(system: str = sys.platform, res=None) -> str | None:
    """Set this process's own limits; ``None``, or the reason one could not be set."""
    if system == 'win32':
        return None  # the parent's Job Object holds the memory limit: see job_limit_reason
    reason = _address_limit_reason(system, res)
    if reason is not None:
        return reason
    if system.startswith('linux'):
        try:
            put_first_for_oom(OOM_SCORE_ADJ)
        except OSError:
            return OOM_FIRST_FAILED
    return None


def job_limit_reason(system: str = sys.platform, in_force: Callable[[int], bool] | None = None) -> str | None:
    """Windows (M1): ``None`` when a Job's memory limit of ``JOB_MEMORY_LIMIT`` holds this process, else the reason.

    Asked only after the request has arrived: the parent assigns the Job first.
    """
    if system != 'win32':
        return None
    if in_force is None:
        from shared.win_job_check import memory_limit_in_force as in_force
    return None if in_force(JOB_MEMORY_LIMIT) else ADDRESS_LIMIT_FAILED


def answer_only(stdout, reason: str) -> int:
    """Reply only ``reason``; ``EXIT_FAILED``."""
    stdout.write(json.dumps(error_reply(reason)))
    stdout.flush()
    return EXIT_FAILED


def refuse(stdin, stdout, reason: str) -> int:
    """Drain the request unread (the parent's write never blocks) and reply only ``reason``."""
    stdin.read(MAX_REQUEST + 1)
    return answer_only(stdout, reason)


def main(exit_now: Callable[[int], None] = os._exit) -> int:
    """The child's entry point: own limits, the request, the Windows Job check, then one read.

    ``MemoryError`` leaves at once with ``EXIT_OUT_OF_MEMORY``.
    """
    try:
        reason = apply_limits()
        if reason is not None:
            return refuse(sys.stdin.buffer, sys.stdout, reason)
        request = sys.stdin.buffer.read(MAX_REQUEST + 1)  # the parent writes it after assigning the Job
        reason = job_limit_reason()
        if reason is not None:
            return answer_only(sys.stdout, reason)
        return run(io.BytesIO(request), sys.stdout)
    except MemoryError:
        exit_now(EXIT_OUT_OF_MEMORY)
        return EXIT_OUT_OF_MEMORY

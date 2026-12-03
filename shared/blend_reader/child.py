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
"""
import json
import os
import sys
import time
from typing import Callable

from shared.archive_rules.errors import ArchiveError
from shared.blend_reader.errors import BlendReadError
from shared.blend_reader.limits import Deadline, ReaderLimits
from shared.blend_reader.read import read_blend_file, read_zip_entry
from shared.blend_reader.reply import build_reply, error_reply
from shared.blend_reader.resolve import resolve_external
from shared.blend_reader.scene_warnings import ReadNotes, scene_warnings

EXIT_OK = 0
EXIT_FAILED = 2
EXIT_OUT_OF_MEMORY = 3
MAX_REQUEST = 64 * 1024
KINDS = ('blend', 'zip')
_REQUIRED = frozenset({'path', 'kind', 'blend_path'})
_OPTIONAL = frozenset({'project_version'})


def parse_request(raw: bytes) -> dict:
    """The checked request; ``ValueError`` names what is wrong."""
    if len(raw) > MAX_REQUEST:
        raise ValueError("bad request: too long")
    request = json.loads(raw)
    if not isinstance(request, dict) or not _REQUIRED <= request.keys() <= _REQUIRED | _OPTIONAL:
        raise ValueError("bad request: wrong keys")
    if request['kind'] not in KINDS or not all(isinstance(request[key], str) for key in _REQUIRED):
        raise ValueError("bad request: wrong values")
    if not isinstance(request.get('project_version'), (str, type(None))):
        raise ValueError("bad request: wrong project_version")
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
    missing = len(external['missing_files']) + external['missing_more']
    notes = ReadNotes(no_camera=scene.no_camera, partial=scene.partial,
                      unchecked_files=scene.dropped_files + scene.unchecked + external['unchecked'])
    warnings = scene_warnings(scene.values, missing, request.get('project_version'), notes)
    return build_reply(scene.values, external, warnings)


def run(stdin, stdout, limits: ReaderLimits = ReaderLimits(),
        clock: Callable[[], float] = time.monotonic) -> int:
    """Read one request from ``stdin`` and print its reply; the exit code."""
    try:
        reply, code = read_scene(parse_request(stdin.read(MAX_REQUEST + 1)), limits, clock), EXIT_OK
    except MemoryError:
        raise
    except OSError as exc:  # its text holds the manager's path; the reason alone is enough
        reply, code = error_reply(exc.strerror or type(exc).__name__), EXIT_FAILED
    except (BlendReadError, ArchiveError, ValueError, RecursionError) as exc:
        reply, code = error_reply(str(exc)), EXIT_FAILED
    except Exception as exc:  # never an exception out of the reader (SC-RD-4)
        reply, code = error_reply(f"unexpected reader error ({type(exc).__name__})"), EXIT_FAILED
    stdout.write(json.dumps(reply))
    stdout.flush()
    return code


def main(exit_now: Callable[[int], None] = os._exit) -> int:
    """The child's entry point; ``MemoryError`` leaves at once with ``EXIT_OUT_OF_MEMORY``."""
    try:
        return run(sys.stdin.buffer, sys.stdout)
    except MemoryError:
        exit_now(EXIT_OUT_OF_MEMORY)
        return EXIT_OUT_OF_MEMORY

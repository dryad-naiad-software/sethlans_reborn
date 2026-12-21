# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The manager's check of the scene reader's reply (Blender scenes SC-RD-10).

The reply is untrusted. :func:`check_reply` takes the child's exit code
and stdout bytes and gives ``(scene_info, None)`` or ``(None, reason)``:

* exit 0 with a scene reply holding exactly :data:`SCHEMA`'s keys, each
  value of its type and range, lists and strings within their caps;
* exit 2 with exactly ``{"error": "<reason>"}``, the reason at most 300
  characters: "the scene could not be read: <reason>";
* exit 3 (the child's ``MemoryError``): the memory reason; stdout unused;
* anything else, a JSON error (``RecursionError`` included) or a value out
  of its range: ``failed`` with :data:`BAD_REPLY`.

Strings are cleaned again with the text rule (``Cc``, ``Cf``, ``Zl`` and
``Zp`` removed); only the checked dict is stored. The schema is the
manager's own: it does not trust the reader's key list.
"""
import json
import re

from shared.blend_reader.outside import MAX_OUTSIDE
from shared.blend_reader.text import clean_str

EXIT_OK = 0
EXIT_FAILED = 2
EXIT_OUT_OF_MEMORY = 3

COULD_NOT_READ = "the scene could not be read: "
TIMEOUT = "reading the scene took longer than 120 s"
OUT_OF_MEMORY = "the scene reader used more than 1 GiB of memory"
BAD_REPLY = COULD_NOT_READ + "the reader's reply was not valid"
ERROR_CHARS = 300

NAME_CHARS = 258
PATH_CHARS = 1024
REASON_CHARS = 300
WARNING_CHARS = 300
MAX_NAMES = 50
MAX_MISSING = 200
MAX_WARNINGS = 20
MAXFRAME = 1_048_574
COUNT_MAX = 2 ** 31 - 1
FILE_KINDS = frozenset({'image', 'library', 'sound', 'movie', 'volume', 'font', 'cache'})
ENGINE_CHOICES = frozenset({'CYCLES', 'BLENDER_EEVEE_NEXT', 'WORKBENCH'})
FEATURE_SETS = frozenset({'SUPPORTED', 'EXPERIMENTAL'})
_VERSION = re.compile(r'\A[0-9]{1,3}\.[0-9]{1,3}\Z')


class BadReply(ValueError):
    """The reply breaks the schema."""


def _int(low, high, nullable=True):
    def check(value):
        if value is None and nullable:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise BadReply
        return value
    return check


def _text(chars, nullable=True):
    def check(value):
        if value is None and nullable:
            return None
        if not isinstance(value, str) or len(value) > chars:
            raise BadReply
        return clean_str(value, chars)
    return check


def _choice(values):
    def check(value):
        if value is not None and value not in values:
            raise BadReply
        return value
    return check


def _fps_base(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= 100:
        raise BadReply
    return float(value)


def _bool(value):
    if value is not None and not isinstance(value, bool):
        raise BadReply
    return value


def _version(value):
    if value is not None and (not isinstance(value, str) or not _VERSION.match(value)):
        raise BadReply
    return value


def _list(item, cap):
    def check(value):
        if not isinstance(value, list) or len(value) > cap:
            raise BadReply
        return [item(entry) for entry in value]
    return check


def _missing(entry):
    if not isinstance(entry, dict) or entry.keys() != {'path', 'kind', 'reason'}:
        raise BadReply
    if entry['kind'] not in FILE_KINDS:
        raise BadReply
    return {'path': _text(PATH_CHARS, False)(entry['path']), 'kind': entry['kind'],
            'reason': _text(REASON_CHARS, False)(entry['reason'])}


SCHEMA = {
    'scene_name': _text(NAME_CHARS),
    'engine': _text(32),
    'engine_choice': _choice(ENGINE_CHOICES),
    'frame_start': _int(0, MAXFRAME),
    'frame_end': _int(0, MAXFRAME),
    'frame_current': _int(-MAXFRAME, MAXFRAME),
    'frame_step': _int(1, MAXFRAME),
    'resolution_x': _int(4, 65_536),
    'resolution_y': _int(4, 65_536),
    'resolution_percentage': _int(1, 32_767),
    'fps': _int(1, 1_000),
    'fps_base': _fps_base,
    'eevee_samples': _int(1, 2_147_483_647),
    'cycles_samples': _int(1, 16_777_216),
    'cycles_feature_set': _choice(FEATURE_SETS),
    'camera_name': _text(NAME_CHARS),
    'uses_compositor': _bool,
    'saved_with': _version,
    'min_blender': _version,
    'scene_count': _int(0, COUNT_MAX, nullable=False),
    'scene_names': _list(_text(NAME_CHARS, False), MAX_NAMES),
    'external_files': _int(0, COUNT_MAX, nullable=False),
    'missing_files': _list(_missing, MAX_MISSING),
    'missing_more': _int(0, COUNT_MAX, nullable=False),
    'outside_files': _list(_missing, MAX_OUTSIDE),
    'outside_unchecked': _int(0, COUNT_MAX, nullable=False),
    'warnings': _list(_text(WARNING_CHARS, False), MAX_WARNINGS),
}


def _object(raw):
    """The reply as a dict; ``BadReply`` for bad JSON, deep nesting or a non-object."""
    try:
        reply = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise BadReply from exc
    if not isinstance(reply, dict):
        raise BadReply
    return reply


def check_scene(reply: dict) -> dict:
    """The checked ``scene_info`` of an exit-0 reply; ``BadReply`` otherwise."""
    if reply.keys() != SCHEMA.keys():
        raise BadReply
    return {key: check(reply[key]) for key, check in SCHEMA.items()}


def check_error(reply: dict) -> str:
    """The failed-read reason of an exit-2 reply; ``BadReply`` otherwise."""
    if reply.keys() != {'error'} or not isinstance(reply['error'], str) or len(reply['error']) > ERROR_CHARS:
        raise BadReply
    reason = clean_str(reply['error'], ERROR_CHARS)
    # The child's own deadline (shared.blend_reader.limits) gives the parent's timeout reason.
    return TIMEOUT if reason == TIMEOUT else COULD_NOT_READ + reason


def check_reply(code, raw: bytes):
    """``(scene_info, None)`` for a good read, else ``(None, reason)``."""
    if code == EXIT_OUT_OF_MEMORY:
        return None, OUT_OF_MEMORY
    if code not in (EXIT_OK, EXIT_FAILED):
        return None, BAD_REPLY
    try:
        reply = _object(raw)
        if code == EXIT_OK:
            return check_scene(reply), None
        return None, check_error(reply)
    except BadReply:
        return None, BAD_REPLY

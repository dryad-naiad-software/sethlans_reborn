# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The manager's strict check of the scene reader's reply (Blender scenes
SC-RD-10, test 7).
"""
import json

import pytest

from shared.blend_reader import REPLY_KEYS
from workers.services.scene_info.reply import BAD_REPLY, OUT_OF_MEMORY, SCHEMA, check_reply

from .test_scene_info_runner import GOOD_SCENE


def _reply(**changes):
    reply = dict(GOOD_SCENE)
    reply.update(changes)
    return json.dumps(reply).encode()


def test_the_schema_is_the_reader_s_reply_shape():
    """SC-RD-10: the manager's own schema names exactly the reader's reply keys."""
    assert set(SCHEMA) == set(REPLY_KEYS) == set(GOOD_SCENE)


def test_a_good_reply_is_kept_and_cleaned():
    """SC-RD-10: strings are cleaned again with the text rule (bidi and zero-width characters go)."""
    info, error = check_reply(0, _reply(scene_name='Sh\u202eot\u200d', warnings=['a\u2028b']))
    assert error is None
    assert info['scene_name'] == 'Shot' and info['warnings'] == ['ab']


BAD = [
    ('unknown key', {'extra': 1}),
    ('missing key', None),
    ('wrong type', {'frame_start': '0'}),
    ('bool as int', {'frame_step': True}),
    ('frame below 0', {'frame_start': -1}),
    ('samples over the cap', {'cycles_samples': 16_777_217}),
    ('fps_base 0', {'fps_base': 0}),
    ('unknown engine choice', {'engine_choice': 'BLENDER_RENDER'}),
    ('bad version text', {'saved_with': '4.5; rm'}),
    ('too many names', {'scene_names': ['s'] * 51}),
    ('too many outside files', {'outside_files': [{'path': 'p', 'kind': 'image', 'reason': 'r'}] * 51}),
    ('outside file with an unknown kind', {'outside_files': [{'path': 'p', 'kind': 'script', 'reason': 'r'}]}),
    ('too many missing files', {'missing_files': [{'path': 'p', 'kind': 'image', 'reason': 'r'}] * 201}),
    ('too many warnings', {'warnings': ['w'] * 21}),
    ('name over 258', {'scene_name': 'n' * 259}),
    ('path over 1024', {'missing_files': [{'path': 'p' * 1025, 'kind': 'image', 'reason': 'r'}]}),
    ('reason over 300', {'missing_files': [{'path': 'p', 'kind': 'image', 'reason': 'r' * 301}]}),
    ('warning over 300', {'warnings': ['w' * 301]}),
    ('unknown file kind', {'missing_files': [{'path': 'p', 'kind': 'script', 'reason': 'r'}]}),
    ('extra missing-file key', {'missing_files': [{'path': 'p', 'kind': 'image', 'reason': 'r', 'x': 1}]}),
]


@pytest.mark.parametrize('changes', [changes for _, changes in BAD], ids=[name for name, _ in BAD])
def test_a_scene_reply_that_breaks_the_schema_is_failed(changes):
    """SC-RD-10: an unknown key, a wrong type or range, a list or string over its cap: ``failed``."""
    if changes is None:
        reply = dict(GOOD_SCENE)
        del reply['warnings']
        raw = json.dumps(reply).encode()
    else:
        raw = _reply(**changes)
    assert check_reply(0, raw) == (None, BAD_REPLY)


@pytest.mark.parametrize('code, raw, expected', [
    (0, json.dumps({'error': 'x'}).encode(), BAD_REPLY),
    (2, _reply(), BAD_REPLY),
    (2, json.dumps({'error': 'e' * 301}).encode(), BAD_REPLY),
    (2, json.dumps({'error': 'x', 'more': 1}).encode(), BAD_REPLY),
    (5, _reply(), BAD_REPLY),
    (3, b'', OUT_OF_MEMORY),
    (2, json.dumps({'error': 'bad\u202e zip'}).encode(), 'the scene could not be read: bad zip'),
], ids=['error reply with exit 0', 'scene reply with exit 2', 'error over 300', 'error with another key',
        'unknown exit code', 'exit 3', 'error cleaned'])
def test_exit_code_and_reply_go_together(code, raw, expected):
    """SC-RD-10: exit 0 needs a scene reply, exit 2 exactly ``{"error"}``; any other pair is ``failed``."""
    info, error = check_reply(code, raw)
    assert info is None and error == expected

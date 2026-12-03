# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Engine mapping, warnings and the version check (Blender scenes SC-RD-6,
SC-RD-8, test 4).
"""
import pytest

from shared.blend_reader import needs_newer_blender, read_blend_file, scene_warnings
from shared.blend_reader.scene_warnings import ReadNotes
from tests.unit.shared._blend_builder import SCENES, BlendFile


@pytest.mark.parametrize('engine, choice', [
    ('CYCLES', 'CYCLES'),
    ('BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT'),
    ('BLENDER_EEVEE_NEXT', 'BLENDER_EEVEE_NEXT'),
    ('BLENDER_WORKBENCH', 'WORKBENCH'),
    ('BLENDER_RENDER', 'BLENDER_EEVEE_NEXT'),
    ('BLENDER_GAME', 'BLENDER_EEVEE_NEXT'),
    ('OCTANE', None),
])
def test_engine_mapping(tmp_path, engine, choice):
    """SC-RD-6, SC-RD-8: Scene.r.engine maps to the job's engine choice; an unknown engine to null and a warning.

    D10, AC-12: the 2.7x engines map to Eevee, as Blender 2.80+ switches them, with no engine warning.
    """
    blend = BlendFile.load('s45.blend')
    blend.set(blend.scene('Shot'), 'r.engine', engine.encode())
    values = read_blend_file(blend.write(tmp_path / 'scene.blend')).values
    assert (values['engine'], values['engine_choice']) == (engine, choice)
    engine_warned = any('render engine' in warning for warning in scene_warnings(values, 0, '4.5'))
    assert engine_warned is (choice is None)


def test_a_negative_current_frame_is_read_and_warned():
    """SC-RD-6, SC-RD-8: s45's current frame -3 stays negative and is warned about."""
    scene = read_blend_file(SCENES / 's45.blend')
    assert scene.values['frame_current'] == -3
    assert scene_warnings(scene.values, 0, '4.5') == [
        "The scene's current frame is -3; Blender frames below 0 are not supported."]


def _no_active_camera(camera_object: bool, strips) -> BlendFile:
    """s45 with Shot.camera unset; its only object a camera or a mesh; Shot's sequencer as given."""
    blend = BlendFile.load('s45.blend')
    shot = blend.scene('Shot')
    blend.set(shot, 'camera', 0)
    blend.set(blend.find(b'OB\0\0')[0], 'type', 11 if camera_object else 1)
    if strips is not None:  # point Shot at Scene's empty Editing block, with or without a strip
        editing = blend.by_old(blend.get(blend.scene('Scene'), 'ed'))
        blend.set(shot, 'ed', editing.old)
        blend.set(editing, 'seqbase.first', 1 if strips else 0)
    return blend


@pytest.mark.parametrize('camera_object, strips, warned', [
    (True, None, False),
    (False, None, True),
    (False, True, False),
    (False, False, True),
], ids=['camera object in the scene', 'no camera at all', 'sequencer strips', 'empty sequencer'])
def test_the_camera_warning_follows_blenders_render_check(tmp_path, camera_object, strips, warned):
    """Blender review M2, SC-RD-8: without Scene.camera, Blender takes a camera object; strips need none.

    An empty Editing block (in every factory-startup file) does not count as using the sequencer.
    """
    scene = read_blend_file(_no_active_camera(camera_object, strips).write(tmp_path / 'scene.blend'))
    assert scene.values['camera_name'] is None
    assert scene.no_camera is warned


CLEAN = {'engine': 'CYCLES', 'engine_choice': 'CYCLES', 'frame_current': 1, 'camera_name': 'Camera',
         'saved_with': '4.5', 'min_blender': '3.6'}

WARNINGS = [
    ('nothing to say', {}, 0, '4.5', []),
    ('newer saved_with', {'saved_with': '5.0', 'min_blender': '4.5'}, 0, '4.5',
     ["Saved with Blender 5.0; this project renders with Blender 4.5."]),
    ('min_blender above the project', {'saved_with': '5.0', 'min_blender': '4.5'}, 0, '4.2', []),
    ('project version unknown', {'saved_with': '5.0'}, 0, None, []),
    ('unknown engine', {'engine': 'OCTANE', 'engine_choice': None}, 0, '4.5',
     ["The scene uses render engine 'OCTANE', which Sethlans does not render."]),
    ('missing files', {}, 7, '4.5', ["7 external files are not in the upload; they will render as missing."]),
    ('no camera', ReadNotes(no_camera=True), 0, '4.5', ["The scene has no camera; Blender will not render it."]),
    ('files not checked', ReadNotes(unchecked_files=3), 0, '4.5',
     ["3 external files could not be checked; the scene is too large to check in full."]),
    ('settings not read', ReadNotes(partial=True), 0, '4.5',
     ["Some scene settings could not be read; the scene is too large to read in full."]),
]


@pytest.mark.parametrize('label, changes, missing, project, expected', WARNINGS, ids=[case[0] for case in WARNINGS])
def test_scene_warnings(label, changes, missing, project, expected):
    """SC-RD-8: each warning, and none when min_blender is above the project (SC-UP-6 refuses instead).

    Blender review M1, M2: the camera and budget warnings come from the read's notes.
    """
    if isinstance(changes, ReadNotes):
        assert scene_warnings(CLEAN, missing, project, changes) == expected
    else:
        assert scene_warnings({**CLEAN, **changes}, missing, project) == expected


@pytest.mark.parametrize('min_blender, version, newer', [
    ('4.5', '4.2', True), ('4.5', '4.5.16', False), ('2.70', '4.5', False), (None, '4.5', False),
])
def test_needs_newer_blender(min_blender, version, newer):
    """SC-RD-8, SC-UP-6: min_blender newer than the job's version blocks the job."""
    assert needs_newer_blender({'min_blender': min_blender}, version) is newer

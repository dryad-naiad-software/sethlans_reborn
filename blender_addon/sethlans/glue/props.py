# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The panel's fields: a ``PropertyGroup`` on ``WindowManager`` (``wm.sethlans``, BA-UI-2).

Every field reads and writes ``STATE.form`` through ``get``/``set``, so
editing it changes neither the scene nor the ``.blend``.  A field the user
left empty (a name) or never set (frames, device, format) shows the scene's
default (BA-UI-4): the ``.blend`` file name, the scene's frames, its Cycles
device, its output format when the farm renders it.  **From scene** forgets
the typed frames.
"""

import bpy

from ..core.facts import PROJECT_EXISTING, PROJECT_NEW, RENDER_ANIMATION, RENDER_STILL
from ..core.payloads import FORMAT_EXTENSIONS
from .state import NO_PROJECT, STATE, default_device, default_format, default_name

PROJECT_MODES = [
    (PROJECT_NEW, "New", "Create a new project on the manager", 0),
    (PROJECT_EXISTING, "Existing", "Add the job to one of the manager's Blender projects", 1),
]
RENDER_MODES = [
    (RENDER_STILL, "Still", "Render one frame", 0),
    (RENDER_ANIMATION, "Animation", "Render a range of frames", 1),
]
DEVICE_ITEMS = [
    ('CPU', "CPU", "Render on the workers' CPUs", 0),
    ('GPU', "GPU", "Render on the workers' graphics cards", 1),
    ('ANY', "Any", "Each worker chooses", 2),
]
FORMAT_LABELS = {
    'PNG': "PNG", 'JPEG': "JPEG", 'OPEN_EXR': "OpenEXR", 'OPEN_EXR_MULTILAYER': "OpenEXR MultiLayer",
    'TIFF': "TIFF", 'BMP': "BMP", 'HDR': "HDR", 'TARGA': "Targa",
}
FORMAT_ITEMS = [(name, FORMAT_LABELS[name], "", number) for number, name in enumerate(FORMAT_EXTENSIONS)]


def _scene():
    return bpy.context.scene


def _engine_device():
    scene = _scene()
    if scene is None or scene.render.engine != 'CYCLES':
        return 'ANY'
    return default_device('CYCLES', scene.cycles.device)


def _scene_format():
    scene = _scene()
    return default_format(scene.render.image_settings.file_format if scene is not None else '')


def _file_name():
    return default_name(bpy.data.filepath)


def _text(key, default):
    def get(_self):
        return STATE.form.get(key) or default()

    def set(_self, value):
        STATE.form[key] = value

    return {'get': get, 'set': set}


def _number(key, scene_attr):
    def get(_self):
        value = STATE.form.get(key)
        if value is not None:
            return value
        scene = _scene()
        return getattr(scene, scene_attr) if scene is not None else 1

    def set(_self, value):
        STATE.form[key] = value

    return {'get': get, 'set': set}


def _choice(key, items, default):
    names = [item[0] for item in items]

    def get(_self):
        value = STATE.form.get(key) or default()
        return names.index(value) if value in names else 0

    def set(_self, number):
        STATE.form[key] = names[number]

    return {'get': get, 'set': set}


def _project_items(_self, _context):
    return STATE.project_items  # kept in STATE, so Blender's references to the strings stay valid


def _project_get(_self):
    wanted = STATE.form.get('project_id')
    return next((item[3] for item in STATE.project_items if item[0] == wanted), 0)


def _project_set(_self, number):
    chosen = next((item[0] for item in STATE.project_items if item[3] == number), NO_PROJECT)
    STATE.form['project_id'] = None if chosen == NO_PROJECT else chosen


def _show_files_get(_self):
    return bool(STATE.form.get('show_files'))


def _show_files_set(_self, value):
    STATE.form['show_files'] = bool(value)


# The fields, defined here rather than inside the annotations (pyflakes reads strings there as names).
FIELDS = {
    'project_mode': bpy.props.EnumProperty(name="Project", items=PROJECT_MODES,
                                           **_choice('project_mode', PROJECT_MODES, lambda: PROJECT_NEW)),
    'project_name': bpy.props.StringProperty(name="Name", description="The new project's name",
                                             **_text('project_name', _file_name)),
    'project': bpy.props.EnumProperty(name="Project", description="One of the manager's Blender projects",
                                      items=_project_items, get=_project_get, set=_project_set),
    'job_name': bpy.props.StringProperty(name="Job name", **_text('job_name', _file_name)),
    'render_mode': bpy.props.EnumProperty(name="Render", items=RENDER_MODES,
                                          **_choice('render_mode', RENDER_MODES, lambda: RENDER_STILL)),
    'frame': bpy.props.IntProperty(name="Frame", **_number('frame', 'frame_current')),
    'frame_start': bpy.props.IntProperty(name="Start", **_number('frame_start', 'frame_start')),
    'frame_end': bpy.props.IntProperty(name="End", **_number('frame_end', 'frame_end')),
    'frame_step': bpy.props.IntProperty(name="Step", **_number('frame_step', 'frame_step')),
    'device': bpy.props.EnumProperty(name="Device", items=DEVICE_ITEMS, **_choice('device', DEVICE_ITEMS, _engine_device)),
    'output_format': bpy.props.EnumProperty(name="Output format", items=FORMAT_ITEMS,
                                            **_choice('output_format', FORMAT_ITEMS, _scene_format)),
    'show_files': bpy.props.BoolProperty(name="Show files", get=_show_files_get, set=_show_files_set),
}


class SethlansProps(bpy.types.PropertyGroup):
    """The panel's fields (``wm.sethlans``); values live in module memory."""

    project_mode: FIELDS['project_mode']
    project_name: FIELDS['project_name']
    project: FIELDS['project']
    job_name: FIELDS['job_name']
    render_mode: FIELDS['render_mode']
    frame: FIELDS['frame']
    frame_start: FIELDS['frame_start']
    frame_end: FIELDS['frame_end']
    frame_step: FIELDS['frame_step']
    device: FIELDS['device']
    output_format: FIELDS['output_format']
    show_files: FIELDS['show_files']

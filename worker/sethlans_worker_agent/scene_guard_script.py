# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene guard of a job, unless an admin uploaded its scene and an admin owns its project (UR-SC-4).

It runs in two places, with the same helper text (``GUARD_HELPER``):

* a ``load_post`` handler, registered by the script that is given to Blender
  **before** the ``.blend`` on its command line (``register_script``), so it
  runs before the scene is evaluated. On a refusal it prints one stderr line
  that starts with ``blender_failure.SCENE_CHECK_MARKER`` and leaves with
  ``SCENE_CHECK_EXIT_CODE``, never reading the refused path;
* the end of the settings script (``append_scene_guard``), after the user's
  settings, so the effects below are in force for the render and what the
  settings changed is checked again.

The guard turns Open Shading Language off in every scene; turns off the
hostname and the ``.blend`` file name in the image metadata stamp of every
scene (``use_stamp_hostname``, ``use_stamp_filename``) after removing every
driver and keyframe in the file, on any ID, that names them
(muting NLA strip curves; ``scene_guard_stamps``; linked ones refuse the job), so a person
never learns the machine's name or the work copy's path (UR-OW-7); redirects every
compositor File Output node into ``<job output>/file_output/`` and refuses a
slot name that is absolute, holds ``:`` or climbs with ``..``; refuses an
Import node whose path comes from a link; and walks every file and folder
path of every ID by Blender's own property definitions (``bl_rna``), only
through types that can reach a path property. A path is judged by its text
(``shared.scene_path_rules``: it must start with ``//`` and stay inside the
work copy) before any file system call; ``realpath`` runs only for a path
that already looks inside, to catch links. A library's own path is read
against the main ``.blend`` (Blender stores an indirect library's path that
way); a linked ID's path against its library. Packed files are not checked;
neither is the scene's ``render.filepath`` (``-o`` replaces it) or the
built-in font. A path property that cannot be read fails the job.

It is a filter, not a sandbox (UR-SC-5). The Blender names used were read
from the real ``bpy`` (4.5, 5.0, 5.3): ``bpy.types``, ``bl_rna.properties``,
``Property.type/subtype/fixed_type``, ``bpy_struct.as_pointer``,
``ID.is_embedded_data``, ``bpy.app.handlers.load_post``/``persistent``,
``CompositorNodeOutputFile.base_path`` (4.x) or ``.directory`` (5.x).
``RenderSettings.use_stamp_hostname`` and ``.use_stamp_filename`` were verified on real bpy 4.5.8 and
5.2.2 and read from Blender's RNA source (``rna_scene.cc``) for 4.1, 4.2 and main; the animation names
used to remove their channels are listed, with where each was verified, in ``scene_guard_stamps``.
"""
from pathlib import Path

from sethlans_worker_agent import job_output
from sethlans_worker_agent.blender_failure import SCENE_CHECK_EXIT_CODE, SCENE_CHECK_MARKER
from sethlans_worker_agent.scene_guard_helper import GUARD_HELPER

WORK_ROOT_KEY = '_scene_work_root'  # the work copy's folder, set in the job's own dict before the script
REGISTER_SUFFIX = '.guard.py'


def append_scene_guard(script_lines, work_root, output_dir):
    """Add the guard and its call to a settings script's lines (UR-SC-4)."""
    script_lines.append("# Scene guard (UR-SC-4)")
    script_lines.append(GUARD_HELPER)
    script_lines.append(f"_sethlans_scene_guard({ascii(str(work_root))}, {ascii(str(output_dir))})")


def register_script(work_root, output_dir):
    """The script Blender runs before the ``.blend`` is read: it registers the guard as a ``load_post`` handler."""
    return "\n".join([
        "import bpy", GUARD_HELPER,
        f"_sethlans_register_scene_guard({ascii(str(work_root))}, {ascii(str(output_dir))}, "
        f"{ascii(SCENE_CHECK_MARKER)}, {SCENE_CHECK_EXIT_CODE})", ""])


def register_path_for(settings_script_path):
    """Where the registration script of a settings script is kept."""
    return str(settings_script_path) + REGISTER_SUFFIX


def write_register_script(settings_script_path, guard):
    """Write the registration script next to the settings script (a guarded job only)."""
    Path(register_path_for(settings_script_path)).write_text(register_script(*guard), encoding='utf-8')


def remove_register_script(settings_script_path):
    """Delete the registration script of a settings script, if there is one."""
    Path(register_path_for(settings_script_path)).unlink(missing_ok=True)


def guarded(job_data):
    """Whether the guard applies: only an explicit ``scene_guard: false`` turns it off (UR-SC-4)."""
    return job_data.get('scene_guard') is not False


def guard_for(job_data):
    """``(work copy folder, job output folder)`` when the job's guard applies, else ``None``.

    A guarded job with no work copy folder is an error: the guard never runs half.
    """
    if not guarded(job_data):
        return None
    work_root = job_data.get(WORK_ROOT_KEY)
    if not work_root:
        raise ValueError("The scene guard applies to this job but its work copy folder is not known.")
    return work_root, job_output.job_output_dir(job_data.get('id'))

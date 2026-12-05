# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The pre-flight check: ``SceneFacts`` + ``SendPlan`` -> findings (BA-PF-1..3).

``evaluate`` is a pure function run at Check and at Send, before packing.
Errors block the send; warnings can be skipped (**Send anyway**).  The rules
that need the packing child's report (PF-E10, -E11, -E12, -W6) are in
``pack_findings``; the farm-version rules (PF-E13, PF-W9) are in
``version_findings``, run here for an existing project and by the send task
after a new project's create answer.

PF-W2 lists only the files the zip of the project folder will not carry
(``zip_package.stays_out``: outside the project folder, or stored by an
absolute path or one leaving the folder); after zipping, ``zip_findings``
lists the files the zip left out (a link, a name the manager refuses, a
file it does not carry) and says when the child's list was cut.

PF-E13 follows the manager's own job rule: the file's minimum Blender (the
``FileGlobal.minversion`` the running Blender writes, from ``FILE_MIN_BLENDER``)
newer than the project's series, compared as ``(major, minor)``.
"""

import os

from .errors import clean_text
from .facts import ERROR, PROJECT_EXISTING, PROJECT_NEW, RENDER_ANIMATION, WARNING, FileItem, finding
from .paths import is_under, outside_folder, path_key
from .payloads import ENGINES, FORMAT_EXTENSIONS, slug
from .zip_package import OUTSIDE_REASON, leftover_route, not_zipped, stays_out

MAX_FRAME = 1048574
NAME_MIN, NAME_MAX = 4, 40
GIB = 1024 ** 3
MAX_SCENE_BYTES = 10 * GIB
OSL_DEVICES = frozenset({'GPU', 'ANY'})
EEVEE_ENGINES = frozenset({'BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT'})
VERSION_CHARS = 32
SCENE_CHARS = 64

# (saved with Blender at least (major, minor), the oldest Blender that opens the file).
# Blender 5.0 to 5.3 write minversion 405; 4.x writes 306, below every farm series.
FILE_MIN_BLENDER = (
    ((5, 0), (4, 5)),
    ((4, 0), (3, 6)),
)

ONLINE_TEXT = (
    "Blender's online access is off (Edit > Preferences > System > Network > Allow Online Access). "
    "Sethlans needs it to reach your farm's manager, even on your local network."
)
TEXTS = {
    'PF-E2': "Connect to a manager first.",
    'PF-E3': "Save the file first; the farm gets the saved file.",
    'PF-E4': "The file has unsaved changes. Save it; the farm gets the saved file.",
    'PF-E5': "The farm does not render with '{engine}'.",
    'PF-E6': "Frames must be 0 to 1048574, start not after end, step 1 or more.",
    'PF-E7': "Names need 4 to 40 characters, with at least one letter or digit.",
    'PF-E8': "Pick a project, or choose New.",
    'PF-E9': "A send is already running.",
    'PF-E10': "The packed file is {size} GiB; the manager takes up to 10 GiB.",
    'PF-E10-ZIP': "The zip of the project folder is {size} GiB; the manager takes up to 10 GiB.",
    'PF-E11': "The saved file renders scene '{saved}', but this panel shows '{shown}'. "
              "Switch to '{shown}' and save, or switch back.",
    'PF-E12': "The scene references a Sethlans connection file; it was not sent.",
    'PF-E13': "The farm's Blender {farm} cannot open files saved with Blender {file}. "
              "Choose a project with Blender {minimum} or newer, or change this project's "
              "Blender version on the manager's project page.",
    'PF-W1': "{n} files are missing on this computer; they render as missing.",
    'PF-W2': "{n} files cannot be packed or zipped; they will be missing on the farm.",
    'PF-W2-CUT': "The packed copy's list of files that stay outside it was cut at 500; more files may be "
                 "missing on the farm.",
    'PF-W3': "The scene has no camera; Blender will not render it.",
    'PF-W4': "The scene writes {scene}; the farm renders frames as {chosen}.",
    'PF-W5': "File Output nodes write files the farm does not collect.",
    'PF-W6': "{n} more files could not be packed.",
    'PF-W7': "This add-on is {mine}; the manager offers {theirs}. Download it from the manager's Plugins page.",
    'PF-W8': "{n} files from outside the .blend's folder will be packed and sent.",
    'PF-W9': "The farm renders this project with Blender {farm}; this file was saved with {file}. "
             "Blender reports possible data loss when it opens a newer file.",
    'PF-W9-EEVEE': " Its Eevee scene renders with Eevee Next.",
    'PF-W10-OSL': "This scene uses Open Shading Language. OSL runs only on the CPU or on OptiX; other cards, "
                  "and an NVIDIA card using CUDA, render without it. Choose CPU.",
    'PF-W10-DENOISER': "This scene uses the OptiX denoiser. It is used only when the worker's Blender uses "
                       "OptiX; otherwise Blender denoises with OpenImageDenoise on the CPU. Choose OpenImageDenoise.",
}
LEFTOVER_REASONS = {
    'volume': "only the first frame would be packed",
    'linked': "used by a linked file",
}


def _version_text(version):
    return '.'.join(str(part) for part in version)


def file_min_blender(blender_version):
    """The oldest Blender ``(major, minor)`` that opens a file saved by ``blender_version``."""
    for saved_from, minimum in FILE_MIN_BLENDER:
        if tuple(blender_version[:2]) >= saved_from:
            return minimum
    return None


def version_findings(blender_version, engine, series):
    """PF-E13 or PF-W9 for a file saved by ``blender_version`` and a project of ``series`` (major, minor)."""
    if not series:
        return []
    series = tuple(series[:2])
    farm, saved = _version_text(series), _version_text(blender_version)
    minimum = file_min_blender(blender_version)
    if minimum is not None and minimum > series:
        text = TEXTS['PF-E13'].format(farm=farm, file=saved, minimum=_version_text(minimum))
        return [finding(ERROR, 'PF-E13', text)]
    if tuple(blender_version[:2]) > series:
        text = TEXTS['PF-W9'].format(farm=farm, file=saved)
        # A 4.x farm Blender reads a 5.x Eevee scene as Eevee Next; a 5.x farm Blender keeps it.
        if blender_version[0] >= 5 and series[0] < 5 and engine in EEVEE_ENGINES:
            text += TEXTS['PF-W9-EEVEE']
        return [finding(WARNING, 'PF-W9', text)]
    return []


def _length_ok(name):
    return NAME_MIN <= len(name.strip()) <= NAME_MAX


def _names_ok(plan):
    """The job name: 4-40 characters and a non-empty slug (it names the output files); a new project's: 4-40."""
    if not _length_ok(plan.job_name) or not slug(plan.job_name.strip()):
        return False
    return plan.project_mode != PROJECT_NEW or _length_ok(plan.project_name)


def _frames_ok(plan):
    frames = (plan.frame_start, plan.frame_end) if plan.render_mode == RENDER_ANIMATION else (plan.frame_start,)
    if any(not isinstance(f, int) or not 0 <= f <= MAX_FRAME for f in frames):
        return False
    if plan.render_mode == RENDER_ANIMATION:
        return plan.frame_start <= plan.frame_end and isinstance(plan.frame_step, int) and plan.frame_step >= 1
    return True


def _errors(facts, plan, connection, task_running):
    errors = []
    if not facts.online_access:
        errors.append(finding(ERROR, 'PF-E1', ONLINE_TEXT))
    if connection is None or not connection.has_token:
        errors.append(finding(ERROR, 'PF-E2', TEXTS['PF-E2']))
    if not facts.is_saved:
        errors.append(finding(ERROR, 'PF-E3', TEXTS['PF-E3']))
    elif facts.is_dirty:
        errors.append(finding(ERROR, 'PF-E4', TEXTS['PF-E4']))
    if facts.engine not in ENGINES:
        errors.append(finding(ERROR, 'PF-E5', TEXTS['PF-E5'].format(engine=facts.engine)))
    if not _frames_ok(plan):
        errors.append(finding(ERROR, 'PF-E6', TEXTS['PF-E6']))
    if not _names_ok(plan):
        errors.append(finding(ERROR, 'PF-E7', TEXTS['PF-E7']))
    if plan.project_mode == PROJECT_EXISTING and not plan.project_id:
        errors.append(finding(ERROR, 'PF-E8', TEXTS['PF-E8']))
    if task_running:
        errors.append(finding(ERROR, 'PF-E9', TEXTS['PF-E9']))
    return errors


def _osl_and_denoiser(facts, plan):
    found = []
    if facts.engine != 'CYCLES':
        return found
    if facts.uses_osl and plan.render_device in OSL_DEVICES:
        found.append(finding(WARNING, 'PF-W10', TEXTS['PF-W10-OSL']))
    if facts.use_denoising and facts.denoiser == 'OPTIX':
        found.append(finding(WARNING, 'PF-W10', TEXTS['PF-W10-DENOISER']))
    return found


def _warnings(facts, plan):
    warnings = []
    if facts.missing_files:
        warnings.append(finding(WARNING, 'PF-W1', TEXTS['PF-W1'].format(n=len(facts.missing_files)),
                                facts.missing_files))
    left_out = stays_out(facts.unpackable, facts.filepath)
    if left_out:
        warnings.append(finding(WARNING, 'PF-W2', TEXTS['PF-W2'].format(n=len(left_out)), left_out))
    if not facts.has_camera:
        warnings.append(finding(WARNING, 'PF-W3', TEXTS['PF-W3']))
    if facts.file_format not in FORMAT_EXTENSIONS:
        text = TEXTS['PF-W4'].format(scene=facts.file_format, chosen=plan.output_format)
        warnings.append(finding(WARNING, 'PF-W4', text))
    if facts.has_file_output_node:
        warnings.append(finding(WARNING, 'PF-W5', TEXTS['PF-W5']))
    if plan.manager_addon_version and plan.manager_addon_version != plan.addon_version:
        text = TEXTS['PF-W7'].format(mine=clean_text(plan.addon_version, VERSION_CHARS),
                                     theirs=clean_text(plan.manager_addon_version, VERSION_CHARS))
        warnings.append(finding(WARNING, 'PF-W7', text))
    outside = outside_folder(facts.packable_files, os.path.dirname(facts.filepath)) if facts.filepath else ()
    if outside:
        warnings.append(finding(WARNING, 'PF-W8', TEXTS['PF-W8'].format(n=len(outside)), outside))
    if plan.project_mode == PROJECT_EXISTING:
        warnings.extend(f for f in version_findings(facts.blender_version, facts.engine, plan.project_series)
                        if f.level == WARNING)
    warnings.extend(_osl_and_denoiser(facts, plan))
    return warnings


def evaluate(facts, plan, connection, task_running=False):
    """Every finding for a send, errors first (BA-PF-1).

    ``connection`` is the stored ``store.Connection`` or ``None``;
    ``task_running`` is ``True`` while another task runs (PF-E9).
    """
    errors = _errors(facts, plan, connection, task_running)
    if plan.project_mode == PROJECT_EXISTING:
        errors.extend(f for f in version_findings(facts.blender_version, facts.engine, plan.project_series)
                      if f.level == ERROR)
    return errors + _warnings(facts, plan)


def has_errors(findings):
    """``True`` when any finding blocks the send."""
    return any(f.level == ERROR for f in findings)


def _gib(size):
    return f"{size / GIB:.1f}"


def _leftover_reason(entry, folder):
    reason = LEFTOVER_REASONS.get(entry['kind'], "could not be packed")
    route = leftover_route(entry)
    if route:
        reason = f"{reason}; {route}"
    return reason if is_under(entry['path'], folder) else f"{reason}; {OUTSIDE_REASON}"


def pack_findings(report, packed_size, facts, plan, handled=frozenset(), zipped=False):
    """The rules after packing: PF-E12, PF-E11, PF-E10 (errors) and PF-W6 (new leftovers).

    ``report`` is the checked child report (``pack_child.read_report``);
    ``packed_size`` the upload's size in bytes (the zip's when ``zipped``),
    ``None`` when no copy was made.  ``handled`` holds the ``path_key`` of
    the leftovers the zip step zipped or listed (``zip_package.Selection``),
    which PF-W6 does not repeat.
    """
    if report['refused']:
        items = [FileItem(path, 'refused', "inside the add-on's user folder") for path in report['refused']]
        return [finding(ERROR, 'PF-E12', TEXTS['PF-E12'], items)]
    found = []
    if report['scene'] != plan.scene_name:
        text = TEXTS['PF-E11'].format(saved=clean_text(report['scene'], SCENE_CHARS),
                                      shown=clean_text(plan.scene_name, SCENE_CHARS))
        found.append(finding(ERROR, 'PF-E11', text))
    if packed_size is not None and packed_size > MAX_SCENE_BYTES:
        text = TEXTS['PF-E10-ZIP' if zipped else 'PF-E10'].format(size=_gib(packed_size))
        found.append(finding(ERROR, 'PF-E10', text))
    known = {path_key(item.path) for item in facts.unpackable + facts.missing_files} | set(handled)
    folder = os.path.dirname(plan.blend_path)
    new = []
    for entry in report['leftover']:
        key = path_key(entry['path'])
        if key not in known:
            known.add(key)
            new.append(FileItem(entry['path'], entry['kind'], _leftover_reason(entry, folder)))
    if new:
        found.append(finding(WARNING, 'PF-W6', TEXTS['PF-W6'].format(n=len(new)), new))
    return found


def zip_findings(selection, facts, truncated=False):
    """PF-W2 after the zip step (BA-ZIP-3, BA-PK-1).

    Lists the files the zip left out (``selection.skipped``, but not those
    PF-W1 listed as missing) and the in-folder files of the first PF-W2
    list it does not carry ("not zipped"); a second PF-W2 says when the
    child's list of leftovers was cut (``truncated``), so the send pauses
    for **Send anyway**.
    """
    missing = {path_key(item.path) for item in facts.missing_files}
    items = [item for item in selection.skipped if path_key(item.path) not in missing]
    items += not_zipped(facts.unpackable, facts.filepath, selection)
    found = [finding(WARNING, 'PF-W2', TEXTS['PF-W2'].format(n=len(items)), items)] if items else []
    if truncated:
        found.append(finding(WARNING, 'PF-W2', TEXTS['PF-W2-CUT']))
    return found

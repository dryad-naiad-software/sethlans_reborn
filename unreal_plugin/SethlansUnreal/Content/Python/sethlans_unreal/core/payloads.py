# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Request bodies, names and result lines of a send (UP-SND-4, UP-SND-5, UP-UI-6); pure, no I/O.

- ``project_body``, ``asset_fields`` and ``submission_body`` are the exact bodies of UP-SND-4's steps 3, 6 and 7
  (``asset_fields`` are the six text parts of the multipart create).
- ``retry_name`` cuts a name so that ``-<4 hex>`` fits in ``limit``; ``asset_name`` is the asset's name (the zip's
  stem, or for an existing zip the stem and the first 12 hex digits of its hash).
- ``job_order`` sends the jobs without sound first, so the project's sound setting ends as it was whenever one
  job with the project's value succeeds; ``job_sound`` gives a job's ``sound`` and the reason it is off;
  ``final_sound`` is the project's setting after the send (the value of the last successful create).
- ``result_lines`` are the lines of UP-UI-6's message.
- ``jobs_from_values`` turns the request's job dictionaries into ``JobFacts``.
"""

import secrets

from .errors import AddonError, clean_text
from .facts import JobFacts

RENDERER = "UNREAL"
SOURCE_TYPE = "shared_project"
PROJECT_NAME_LIMIT = 40
ASSET_NAME_LIMIT = 255
HASH_CHARS = 12
NO_AUDIO_REASON = "no audio output in the preset"
PROJECT_OFF_REASON = "the project's sound is off"
SOUND_OFF_TEXT = ("The project's sound setting is now off. "
                  "Turn it on again on the project page before sending jobs with sound.")
DISCOVERING_TEXT = ("Most versions start as DISCOVERING. Rules checked after the shots are read "
                    "(frame rate, sound, frame step, handles) show later as ERROR on the project page.")
BROWSER_NOTE = "Your browser will warn about the manager's certificate, as it does for the web page."
JOB_KEYS = ("index", "name", "enabled", "map_path", "sequence_path", "config_mode", "preset_path", "has_audio_output",
            "graph_problem")
BAD_JOBS_TEXT = "The list of jobs sent to the background process was not understood."
_UNITS = ((1024 ** 3, "GB"), (1024 ** 2, "MB"), (1024, "KB"))


def project_body(name, engine_build):
    """``POST /api/projects/`` (UP-SND-4 step 3)."""
    return {'name': name, 'renderer': RENDERER, 'engine_build': engine_build}


def retry_name(name, limit, tag=None):
    """``name`` cut so that ``-<tag>`` (4 hex digits unless given) fits in ``limit`` characters."""
    tag = tag or secrets.token_hex(2)
    return f"{name[:limit - len(tag) - 1]}-{tag}"


def asset_name(zip_stem, sha256, existing):
    """The zip's stem; for an existing zip ``<stem>-<first 12 hex of the hash>``; cut to 255."""
    name = f"{zip_stem}-{sha256[:HASH_CHARS]}" if existing else zip_stem
    return name[:ASSET_NAME_LIMIT]


def asset_fields(project_id, name, archive_path, uproject_path, sha256):
    """The six text parts of ``POST /api/assets/`` (UP-SND-4 step 6), in order."""
    return [('project', project_id), ('name', name), ('source_type', SOURCE_TYPE), ('archive_path', archive_path),
            ('uproject_path', uproject_path), ('archive_sha256', sha256)]


def _sound_off_graph(job):
    return job.config_mode == 'graph' and not job.has_audio_output


def job_order(jobs):
    """The graph jobs without an audio output node first, the order otherwise unchanged (UP-SND-4)."""
    return sorted(jobs, key=lambda job: not _sound_off_graph(job))


def job_sound(job, project_sound):
    """``(sound, reason)``: ``reason`` says why ``sound`` is off, ``None`` when it is on."""
    if _sound_off_graph(job):
        return False, NO_AUDIO_REASON
    if not project_sound:
        return False, PROJECT_OFF_REASON
    return True, None


def submission_body(asset_id, job, sound):
    """``POST /api/sequence-submissions/`` (UP-SND-4 step 7)."""
    return {'asset': asset_id, 'map': job.map_path, 'sequence': job.sequence_path, 'preset': job.preset_path,
            'sound': sound}


def final_sound(results, sound_before):
    """The project's sound after the send: the ``sound`` of the last successful create, else ``sound_before``."""
    after = sound_before
    for result in results:
        if result['ok']:
            after = result['sound']
    return after


def job_line(result):
    """One job's line of UP-UI-6."""
    if not result['ok']:
        return f"{result['name']}: {result['error']}"
    line = f"{result['name']}: version {result['version']}, {result['status']}"
    if result['reason']:
        line += f", sent without sound ({result['reason']})"
    return line


def result_lines(results, project_name, sound_before, sound_after):
    """"Sent to project <name>:", one line per job, and the sound warning only when the setting changed."""
    lines = [f"Sent to project {project_name}:"] + [job_line(result) for result in results]
    if sound_before != sound_after:
        lines.append(SOUND_OFF_TEXT)
    return lines


def progress_text(label, done, total):
    """``zipping 42 % (1.2 of 2.9 GB)``."""
    percent = int(done * 100 / total) if total else 100
    for size, unit in _UNITS:
        if total >= size:
            return f"{label} {percent} % ({done / size:.1f} of {total / size:.1f} {unit})"
    return f"{label} {percent} % ({done} of {total} bytes)"


def _job_ok(raw):
    return (isinstance(raw, dict) and set(raw) == set(JOB_KEYS)
            and isinstance(raw['index'], int) and not isinstance(raw['index'], bool)
            and all(isinstance(raw[key], str)
                    for key in ('name', 'map_path', 'sequence_path', 'config_mode', 'graph_problem'))
            and isinstance(raw['enabled'], bool) and isinstance(raw['has_audio_output'], bool)
            and (raw['preset_path'] is None or isinstance(raw['preset_path'], str)))


def jobs_from_values(raw):
    """``JobFacts`` of the request's job dictionaries; ``AddonError`` when they are not exactly the facts' fields."""
    if not isinstance(raw, list) or not all(_job_ok(item) for item in raw):
        raise AddonError(BAD_JOBS_TEXT)
    try:
        return tuple(JobFacts(**{**item, 'name': clean_text(item['name'], 200)}) for item in raw)
    except ValueError:
        raise AddonError(BAD_JOBS_TEXT) from None

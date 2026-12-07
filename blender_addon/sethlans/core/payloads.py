# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Request bodies of a send, from a ``SendPlan`` and ``SceneFacts`` (BA-UP-4).

- ``render_engine``: ``CYCLES`` as is; ``BLENDER_EEVEE`` and
  ``BLENDER_EEVEE_NEXT`` to ``BLENDER_EEVEE_NEXT`` (the farm's Eevee);
  ``BLENDER_WORKBENCH`` to ``WORKBENCH``.
- ``render_settings``: only the output keys, as the manager's web form
  sends them: the file format, plus JPEG quality or EXR colour depth (the
  scene's when the chosen format is the scene's own, else 90 and ``16``).
  No samples or resolution keys, so the scene keeps its own.
- ``output_file_pattern``: ``//render/<slug>_####<ext>``, the web form's
  slug and extensions.
- ``cycles_feature_set`` is never sent (the manager's default is the
  scene's own).
- The scene upload is ``<file stem>.blend``, or ``scene.zip`` with the
  ``.blend``'s name in it as ``blend_path`` (BA-ZIP-4).
"""

import datetime
import re
import secrets

from .facts import RENDER_ANIMATION

RENDERER = "BLENDER"
ENGINES = {
    'CYCLES': 'CYCLES',
    'BLENDER_EEVEE': 'BLENDER_EEVEE_NEXT',
    'BLENDER_EEVEE_NEXT': 'BLENDER_EEVEE_NEXT',
    'BLENDER_WORKBENCH': 'WORKBENCH',
}
# The farm's output formats (the manager's OutputFormat) and their extensions.
FORMAT_EXTENSIONS = {
    'PNG': '.png', 'JPEG': '.jpg', 'OPEN_EXR': '.exr', 'OPEN_EXR_MULTILAYER': '.exr',
    'TIFF': '.tif', 'BMP': '.bmp', 'HDR': '.hdr', 'TARGA': '.tga',
}
EXR_FORMATS = frozenset({'OPEN_EXR', 'OPEN_EXR_MULTILAYER'})
EXR_DEPTHS = ('16', '32')
DEFAULT_FORMAT = 'PNG'
DEFAULT_JPEG_QUALITY = 90
DEFAULT_EXR_DEPTH = '16'
ASSET_NAME_MAX = 255
ZIP_FILE_NAME = "scene.zip"
_SLUG_RUN = re.compile(r"[^a-z0-9]+")


def slug(name):
    """The web form's slug: lower case, runs of other characters to ``_``, trimmed."""
    return _SLUG_RUN.sub('_', name.lower()).strip('_')


def output_pattern(job_name, output_format):
    """``//render/<slug>_####<ext>``."""
    return f"//render/{slug(job_name)}_####{FORMAT_EXTENSIONS.get(output_format, '.png')}"


def render_settings(facts, output_format):
    """The output keys of ``render_settings``."""
    settings = {'render.image_settings.file_format': output_format}
    own = output_format == facts.file_format
    if output_format == 'JPEG':
        quality = facts.jpeg_quality if own and isinstance(facts.jpeg_quality, int) else DEFAULT_JPEG_QUALITY
        settings['render.image_settings.quality'] = min(100, max(1, quality))
    elif output_format in EXR_FORMATS:
        depth = facts.color_depth if own and facts.color_depth in EXR_DEPTHS else DEFAULT_EXR_DEPTH
        settings['render.image_settings.color_depth'] = depth
    return settings


def project_body(plan):
    """``POST /api/projects/``: the name and the renderer; the manager picks its default Blender."""
    return {'name': plan.project_name.strip(), 'renderer': RENDERER}


def file_stem(blend_path):
    """The ``.blend`` file's name without its extension."""
    name = blend_path.replace('\\', '/').rsplit('/', 1)[-1]
    return name[:-6] if name.lower().endswith('.blend') else name


def upload_file_name(blend_path):
    """The upload's file name, ``<file stem>.blend`` (shown as the asset's ``file_name``)."""
    return f"{file_stem(blend_path)}.blend"


def asset_name(blend_path, now=None, tag=None):
    """``<file stem>-<UTC yyyymmdd-hhmmss>-<4 hex>``, cut to 255 characters (asset names are unique)."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    tag = tag or secrets.token_hex(2)
    suffix = f"-{now.strftime('%Y%m%d-%H%M%S')}-{tag}"
    return file_stem(blend_path)[:ASSET_NAME_MAX - len(suffix)] + suffix


def _render_body(plan, facts, asset_id):
    return {
        'name': plan.job_name.strip(),
        'asset_id': asset_id,
        'start_frame': plan.frame_start,
        'end_frame': plan.frame_end,
        'render_engine': ENGINES[facts.engine],
        'render_device': plan.render_device,
        'render_settings': render_settings(facts, plan.output_format),
        'output_file_pattern': output_pattern(plan.job_name.strip(), plan.output_format),
    }


def job_body(plan, facts, asset_id):
    """``POST /api/jobs/`` for a still: one frame (``start_frame == end_frame``)."""
    body = _render_body(plan, facts, asset_id)
    body['end_frame'] = body['start_frame']
    return body


def animation_body(plan, facts, asset_id, project_id):
    """``POST /api/animations/``: the job keys plus ``project`` and ``frame_step``."""
    body = _render_body(plan, facts, asset_id)
    body['project'] = project_id
    body['frame_step'] = plan.frame_step
    return body


def render_request(plan, facts, asset_id, project_id):
    """``(endpoint kind, body)`` for the plan's render mode: ``'animation'`` or ``'job'``."""
    if plan.render_mode == RENDER_ANIMATION:
        return 'animation', animation_body(plan, facts, asset_id, project_id)
    return 'job', job_body(plan, facts, asset_id)

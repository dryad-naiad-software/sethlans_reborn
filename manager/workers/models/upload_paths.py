# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

import uuid
from pathlib import Path
from django.utils.text import slugify


def project_media_dir(project_id):
    """VO-DEL-1: ``assets/<project uuid>``, the one media folder of a Blender project's files.

    The canonical 36-character form, so a project delete removes the whole
    folder by the project's id.  Rows made before keep their stored names
    (the old 8-character folders, which nothing removes).

    Raises:
        ValueError: ``project_id`` is not a UUID.
    """
    return f'assets/{uuid.UUID(str(project_id))}'


def asset_upload_path(instance, filename):
    """
    Generates a unique storage name for an asset's scene file (Blender scenes SC-UP-3).

    ``<project uuid>/<asset_short_uuid>.<scene_kind>``, relative to
    ``SCENE_ROOT`` (``SceneStorage``), with the project's canonical
    36-character UUID, the folder a project delete removes.  The extension
    is the detected kind (``instance.scene_kind``, ``blend`` when blank),
    never the client's file name.  Migrations 0001 and 0021 reference this
    function by name.

    Args:
        instance (Asset): The asset instance being saved.
        filename (str): The original filename of the uploaded file (not used).

    Returns:
        str: The generated storage name.
    """
    kind = instance.scene_kind or 'blend'
    asset_short_uuid = uuid.uuid4().hex[:8]
    return f'{uuid.UUID(str(instance.project_id))}/{asset_short_uuid}.{kind}'


def job_output_upload_path(instance, filename):
    """
    Generates a descriptive upload path for a Job's output file.
    - For animation frames, it groups them under a slugified animation name directory.
    - For standalone jobs, it creates a slugified job name directory.
    Example (Animation): media/assets/<project uuid>/outputs/my-cool-animation-999/<filename>
    Example (Standalone): media/assets/<project uuid>/outputs/my-test-job-123/<filename>

    Args:
        instance (Job): The job instance being saved.
        filename (str): The original filename of the output file.

    Returns:
        str: The generated file path.
    """
    # Check if the job is part of an animation
    if instance.animation:
        # Group by slugified parent animation name and ID
        slug = slugify(instance.animation.name)
        job_dir = f"{slug}-{instance.animation.id}"
    else:
        # Standalone job, group by its own slugified name and ID
        slug = slugify(instance.name)
        job_dir = f"{slug}-{instance.id}"

    return f'{project_media_dir(instance.asset.project_id)}/outputs/{job_dir}/{filename}'


def tiled_job_output_upload_path(instance, filename):
    """
    Generates a descriptive upload path for a TiledJob's final assembled output.
    Example: media/assets/<project uuid>/outputs/my-tiled-render-abc12345/<filename>

    Args:
        instance (TiledJob): The TiledJob instance being saved.
        filename (str): The original filename of the output file.

    Returns:
        str: The generated file path.
    """
    slug = slugify(instance.name)
    job_dir = f"{slug}-{str(instance.id)[:8]}"
    return f'{project_media_dir(instance.project_id)}/outputs/{job_dir}/{filename}'


def animation_frame_output_upload_path(instance, filename):
    """
    Generates a descriptive upload path for an assembled AnimationFrame output.
    Example: media/assets/<project uuid>/outputs/my-cool-animation-456/<filename>

    Args:
        instance (AnimationFrame): The AnimationFrame instance being saved.
        filename (str): The original filename of the output file.

    Returns:
        str: The generated file path.
    """
    slug = slugify(instance.animation.name)
    anim_dir = f"{slug}-{instance.animation.id}"
    return f'{project_media_dir(instance.animation.project_id)}/outputs/{anim_dir}/{filename}'


def animation_video_upload_path(instance, filename):
    """
    Generates a descriptive upload path for an Animation's assembled video file.
    Example: media/assets/<project uuid>/outputs/<slug>-<animation_id>/video/<filename>

    Args:
        instance (Animation): The animation instance being saved.
        filename (str): The original filename of the video file.

    Returns:
        str: The generated file path.
    """
    slug = slugify(instance.name)
    anim_dir = f"{slug}-{instance.id}"
    return f'{project_media_dir(instance.project_id)}/outputs/{anim_dir}/video/{filename}'


# ``animation_video_upload_path`` above is no longer used by any model; it
# stays defined because migration 0014 imports it by name.


def animation_video_dir(animation, video_id):
    """The folder of one video of ``animation``: named by its id, so a new video must not find it there (#948)."""
    slug = slugify(animation.name) or 'animation'
    return f'{project_media_dir(animation.project_id)}/outputs/{slug}-{animation.pk}/videos/{video_id}'


def animation_video_name(animation, video_id, container):
    """VO-VID-10: the manager-made storage name of one video of ``animation``.

    ``assets/<project uuid>/outputs/<slug>-<animation id>/videos/<video id>/<slug>.<container>``;
    a retry of the same video reuses it.
    """
    slug = slugify(animation.name) or 'animation'
    return f'{animation_video_dir(animation, video_id)}/{slug}.{container}'


def thumbnail_upload_path(instance, filename):
    """
    Generates a descriptive upload path for a thumbnail.
    The final name is a slug of the instance's name, its primary key, and a suffix.
    Example: media/assets/<project uuid>/thumbnails/my-cool-job-123_thumbnail.png
    An instance with no project (none of the models) keeps the old
    ``assets/unknown_project/`` folder.

    Args:
        instance (Model): The model instance being saved.
        filename (str): The original filename of the thumbnail (used for extension).

    Returns:
        str: The generated file path.
    """
    from workers.models import AnimationFrame

    extension = Path(filename).suffix or ".png"
    base_stem = "unknown-thumbnail"
    project_id = None

    # Resolve name, pk, and project_id based on instance type
    if hasattr(instance, 'project'):
        project_id = instance.project_id
    elif hasattr(instance, 'asset'):
        project_id = instance.asset.project_id
    elif hasattr(instance, 'animation'):
        project_id = instance.animation.project_id

    if isinstance(instance, AnimationFrame):
        name = instance.animation.name
        pk = instance.animation.id
        # Add frame number for clarity, though parent animation ID provides uniqueness
        base_stem = f"{slugify(name)}-{pk}-frame-{instance.frame_number}"
    elif hasattr(instance, 'name') and hasattr(instance, 'pk'):
        name = instance.name
        pk = instance.pk
        if isinstance(pk, uuid.UUID):
            pk = str(pk)[:8]
        base_stem = f"{slugify(name)}-{pk}"

    folder = project_media_dir(project_id) if project_id else "assets/unknown_project"
    final_filename = f"{base_stem}_thumbnail{extension}"

    return f'{folder}/thumbnails/{final_filename}'

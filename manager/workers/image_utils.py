# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A collection of utility functions for image processing tasks.

This module provides helpers for generating thumbnails from source images
using the Pillow library. It is used by the manager to create previews
for the UI.
"""
import logging
import io
from pathlib import Path

from PIL import Image, UnidentifiedImageError
from PIL.Image import DecompressionBombError
from django.core.files.base import ContentFile

from . import picture_work
from .constants import PILLOW_OPEN_FORMATS

logger = logging.getLogger(__name__)

THUMBNAIL_WIDTH = 256
# A taller shape gets no thumbnail: at this fixed width it would be far too large (#865).
MAX_HEIGHT_PER_WIDTH = 16


def eight_bit_grey(image):
    """A 16-bit grey image as 8-bit grey (its high byte); any other image as it is (#662).

    Pillow clips instead of scaling when it narrows 16-bit grey, and its
    resize garbles the big-endian mode (``I;16B``).
    """
    if not image.mode.startswith('I;16'):
        return image
    return image.convert('I').point([value >> 8 for value in range(65536)], 'L')


def generate_thumbnail(source_file_field, formats=PILLOW_OPEN_FORMATS, max_pixels=None):
    """
    Generates a thumbnail with a fixed width, preserving the aspect ratio.

    This function opens an image, resizes it to a fixed width defined by
    THUMBNAIL_WIDTH, and calculates the height proportionally. It returns
    the result as a Django ContentFile, ready to be saved to an ImageField.

    Args:
        source_file_field (django.db.models.fields.files.FieldFile): The source
            image file field from a Django model instance (e.g., job.output_file).
        formats (tuple): The only Pillow readers tried on the file (#660).
        max_pixels (int or None): A picture with more pixels is not read (#861).

    Returns:
        ContentFile or None: A new ContentFile containing the PNG thumbnail data,
                             or None if the source image cannot be processed or is
                             more than MAX_HEIGHT_PER_WIDTH times as tall as wide
                             or asks for too much work (``picture_work``).
    """
    if not source_file_field:
        return None

    try:
        # Open the source image using a context manager
        with source_file_field.open(mode='rb') as f:
            img = picture_work.open_picture(f, formats)
            if max_pixels and img.size[0] * img.size[1] > max_pixels:
                logger.warning("No thumbnail for %s: %dx%d pixels are too many.", source_file_field.name, *img.size)
                return None
            width, height = img.size
            if height > MAX_HEIGHT_PER_WIDTH * width:
                logger.warning("No thumbnail for %s: %dx%d is too tall for its width.", source_file_field.name, width, height)
                return None
            picture_work.check(img)
            img = eight_bit_grey(img)

            # Calculate the new height to maintain aspect ratio
            if width == 0:
                return None  # Avoid division by zero

            aspect_ratio = height / width
            new_height = max(1, int(THUMBNAIL_WIDTH * aspect_ratio))

            # Resize using a high-quality downsampling filter
            img = img.resize((THUMBNAIL_WIDTH, new_height), Image.Resampling.LANCZOS)

            # Save the thumbnail to an in-memory buffer
            buffer = io.BytesIO()
            img.save(buffer, format='PNG')
            buffer.seek(0)

            # Create a Django-compatible file object
            file_name = f"thumb_{Path(source_file_field.name).stem}.png"
            return ContentFile(buffer.getvalue(), name=file_name)

    except picture_work.Refused as reason:
        logger.warning("No thumbnail for %s: %s.", source_file_field.name, reason)
        return None

    except DecompressionBombError:  # a very large picture is nothing wrong
        logger.warning("No thumbnail for %s: the picture has too many pixels for a preview.", source_file_field.name)
        return None

    except UnidentifiedImageError:
        logger.warning(
            f"Cannot generate thumbnail for {source_file_field.name}: "
            "format not readable by Pillow (e.g., EXR or HDR). "
            "Skipping thumbnail generation."
        )
        return None

    except Exception as e:
        logger.error(f"Failed to generate thumbnail for {source_file_field.name}: {e}", exc_info=True)
        return None

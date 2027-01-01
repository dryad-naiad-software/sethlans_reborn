# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The stored name of a worker's picture follows the picture's real format."""
import io

import pytest
from PIL import Image

from workers.constants import FORMAT_EXTENSIONS, PILLOW_FORMAT_NAMES
from workers.views.stored_names import stored_name
from workers.views.upload_helpers import validate_upload

CONTENT = {'.exr': b'\x76\x2f\x31\x01' + bytes(60), '.hdr': b'#?RADIANCE\n' + bytes(60)}


def picture(name, pillow_format='PNG', data=None):
    """An upload named ``name`` with real content of the format."""
    file = io.BytesIO(data or b'')
    if data is None:
        Image.new('RGB', (4, 4)).save(file, format=pillow_format)
        file.seek(0)
    file.name, file.size = name, len(file.getvalue())
    return file


@pytest.mark.parametrize('upper', [False, True], ids=['lower', 'upper'])
@pytest.mark.parametrize('blender_format', FORMAT_EXTENSIONS)
def test_every_output_format_keeps_its_name(blender_format, upper):
    """Each format a job may render passes under the name a worker gives it, in upper case too."""
    ending = FORMAT_EXTENSIONS[blender_format]
    file = picture('shot_0001' + (ending.upper() if upper else ending), PILLOW_FORMAT_NAMES.get(blender_format),
                   CONTENT.get(ending))
    assert validate_upload(file) is None
    assert stored_name(file) == f'shot_0001{ending}'
    assert file.tell() == 0


@pytest.mark.parametrize('sent, pillow_format, stored', [
    ('a.jpeg', 'JPEG', 'a.jpg'),
    ('a.TIFF', 'TIFF', 'a.tif'),
    ('a.png', 'JPEG', 'a.jpg'),
    ('a.html', 'PNG', 'a.html.png'),
    ('a.svg', 'TGA', 'a.svg.tga'),
    ('a.0007', 'PNG', 'a.0007.png'),
    ('a', 'BMP', 'a.bmp'),
])
def test_another_ending_is_corrected_from_the_content(sent, pillow_format, stored):
    """A known ending of another format is replaced; anything else stays in the name, in front of the right one."""
    assert stored_name(picture(sent, pillow_format)) == stored


@pytest.mark.parametrize('stem, kept', [('a' * 300, 'a' * 196), ('\u96ea' * 100, '\u96ea' * 65)], ids=['ascii', 'three-bytes'])
def test_a_long_name_is_cut_to_what_a_file_system_takes(stem, kept):
    """200 bytes with the ending, and never half a character."""
    assert stored_name(picture(f'{stem}.png')) == f'{kept}.png'


def test_a_jpeg_with_more_pictures_behind_the_first_is_a_jpeg():
    """Pillow calls it MPO; it is stored as .jpg like every JPEG."""
    file = io.BytesIO()
    Image.new('RGB', (4, 4)).save(file, format='MPO', save_all=True, append_images=[Image.new('RGB', (4, 4))])
    assert stored_name(picture('a.jpg', data=file.getvalue())) == 'a.jpg'

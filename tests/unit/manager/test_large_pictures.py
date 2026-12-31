# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for the larger pictures of results (#873): what they look like, their cache, one at a time."""

import io
import os
import re
import struct
import threading
import time
import zlib
from pathlib import Path

import pytest
from django.core.files.storage import FileSystemStorage
from django.db.models.fields.files import FieldFile
from PIL import Image, ImageCms, PngImagePlugin

from workers.models import Job
from workers.services import large_picture_cache as cache
from workers.services import large_pictures

SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()
GREY = (128, 128, 128)


@pytest.fixture(autouse=True)
def folder(settings, tmp_path):
    settings.LARGE_PICTURE_ROOT = tmp_path / 'large'
    return tmp_path / 'large'


@pytest.fixture
def stored(tmp_path):
    """Store an image (or raw bytes) as a result file."""
    def _stored(content, name='frame.png', **options):
        path = tmp_path / name
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            content.save(path, **options)
        file = FieldFile(Job(), Job._meta.get_field('output_file'), name)
        file.storage = FileSystemStorage(tmp_path)
        return file
    return _stored


def _made(file):
    _key, data = large_pictures.picture_of(file)
    image = Image.open(io.BytesIO(data))
    image.load()
    assert image.format == 'JPEG'
    return image


def _near(pixel, wanted):
    return all(abs(is_now - was) <= 3 for is_now, was in zip(pixel, wanted, strict=True))


@pytest.mark.parametrize('size, expected', [
    ((1920, 1080), (1280, 720)), ((1000, 1600), (800, 1280)), ((640, 360), (640, 360)), ((3000, 2), (1280, 1)),
])
def test_the_size(stored, size, expected):
    """#873: at most 1280 pixels on the long side, never larger than the result."""
    assert _made(stored(Image.new('RGB', size))).size == expected


@pytest.mark.parametrize('image, options, mode, colour', [
    (Image.new('RGB', (40, 40), (200, 10, 10)), {}, 'RGB', (200, 10, 10)),
    (Image.new('RGBA', (40, 40), (200, 10, 10, 255)), {}, 'RGB', (200, 10, 10)),
    (Image.new('RGBA', (40, 40), (200, 10, 10, 0)), {}, 'RGB', GREY),
    (Image.new('RGBA', (40, 40), (255, 255, 255, 128)), {}, 'RGB', (192, 192, 192)),
    (Image.new('LA', (40, 40), (255, 0)), {}, 'L', (128,)),
    (Image.new('RGB', (40, 40), (200, 10, 10)).quantize(4), {}, 'RGB', (200, 10, 10)),
    (Image.new('RGB', (40, 40), (200, 10, 10)), {'transparency': (200, 10, 10)}, 'RGB', GREY),
    (Image.new('1', (40, 40), 1), {}, 'L', (255,)),
    (Image.new('I;16', (40, 40), 0x8000), {}, 'L', (128,)),
], ids=['colour', 'opaque', 'transparent', 'half', 'grey-transparent', 'palette', 'one-colour-transparent', 'bits', '16-bit'])
def test_the_colours(stored, image, options, mode, colour):
    """#873: grey behind transparent parts; 16-bit grey scaled, not clipped (#662)."""
    made = _made(stored(image, **options))
    pixel = made.getpixel((20, 20))
    assert made.mode == mode and _near(pixel if isinstance(pixel, tuple) else (pixel,), colour)


@pytest.mark.parametrize('mode, kept', [('RGB', True), ('RGBA', True), ('L', False)])
def test_the_colour_profile_stays_when_it_fits(stored, mode, kept):
    """#873: the browser shows the same colours as for the full picture."""
    made = _made(stored(Image.new(mode, (40, 40)), icc_profile=SRGB))
    assert made.info.get('icc_profile') == (SRGB if kept else None)


def _png_text(text):
    info = PngImagePlugin.PngInfo()
    info.add_text('comment', text)
    return info


@pytest.mark.parametrize('name, options', [
    ('frame.jpg', {'comment': b'x' * 65533}), ('frame.png', {'pnginfo': _png_text('x')}),
    ('long.png', {'pnginfo': _png_text('x' * 70000)}),
], ids=['jpeg', 'png', 'png-too-long-for-a-jpeg'])
def test_a_comment_in_the_result(stored, name, options):
    """#873: it is left out, however long it is, and the picture is made."""
    file = stored(Image.new('RGB', (40, 40)), name, **options)
    with Image.open(file.path) as image:
        assert image.info['comment']
    assert 'comment' not in _made(file).info


def _header_only(width, height):
    def chunk(name, data):
        return struct.pack('>I', len(data)) + name + data + struct.pack('>I', zlib.crc32(name + data))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)) + chunk(b'IDAT', b'')


@pytest.mark.parametrize('content', [
    b'\x76\x2f\x31\x01' + bytes(64), b'#?RADIANCE\n', b'', _header_only(8193, 4320), Image.new('RGB', (10, 161)),
    Image.new('F', (10, 10)),
], ids=['exr', 'hdr', 'empty', 'too-many-pixels', 'too-tall', '32-bit'])
def test_what_gets_none(stored, content, folder):
    """#873: no reader for it, or a shape the small previews refuse too (#861, #865)."""
    file = stored(content, 'frame.tif' if isinstance(content, Image.Image) else 'frame.png')
    assert not large_pictures.can_make(file) and large_pictures.picture_of(file) is None
    assert not folder.exists()


def test_the_largest_shapes_are_allowed(stored):
    """#873: exactly 8192 x 4320, and exactly 16 times as tall as wide."""
    assert large_pictures.can_make(stored(_header_only(8192, 4320)))
    assert large_pictures.can_make(stored(Image.new('RGB', (10, 160)), 'tall.png'))


def test_a_broken_result(stored, folder):
    """#873: a good header and nothing behind it: none, no error, nothing kept."""
    file = stored(_header_only(64, 64))
    assert large_pictures.can_make(file) and large_pictures.picture_of(file) is None
    assert not folder.exists()


@pytest.mark.parametrize('error', [PermissionError(13, 'busy'), MemoryError()], ids=['busy', 'memory'])
def test_a_passing_error_is_not_remembered(stored, mocker, error):
    """#873: a file that cannot be opened for a moment has no picture now, and one as soon as it can be."""
    file = stored(Image.new('RGB', (40, 40)))
    opened = mocker.patch.object(large_pictures.Image, 'open', side_effect=error)
    assert not large_pictures.can_make(file) and large_pictures.picture_of(file) is None
    mocker.stop(opened)
    assert large_pictures.can_make(file) and large_pictures.picture_of(file)


def test_made_once_until_the_result_is_written_again(stored, folder, mocker):
    """#873: the second time from the cache; the same name with another picture is another key."""
    make = mocker.spy(large_pictures, '_make')
    file = stored(Image.new('RGB', (40, 40), (200, 10, 10)))
    key, data = large_pictures.picture_of(file)
    assert large_pictures.picture_of(file) == (key, data) and make.call_count == 1
    stored(Image.new('RGB', (40, 40), (10, 10, 200)))
    os.utime(file.path, ns=(1, 1))  # another time, also on a file system that counts in seconds
    assert _near(_made(file).getpixel((20, 20)), (10, 10, 200)) and large_pictures.current_key(file) != key


def test_the_folder_may_be_deleted_and_may_be_unusable(stored, folder):
    """#873: it is made again; when it cannot be written, the picture is given all the same."""
    file = stored(Image.new('RGB', (40, 40)))
    key, data = large_pictures.picture_of(file)
    (folder / f'{key}.jpg').unlink()
    folder.rmdir()
    assert large_pictures.picture_of(file) == (key, data) and (folder / f'{key}.jpg').read_bytes() == data
    (folder / f'{key}.jpg').unlink()
    folder.rmdir()
    folder.write_bytes(b'')  # a file in its place
    assert large_pictures.picture_of(file) == (key, data)


def _names(folder):
    """The names in the folder; of a picture's key (one letter 64 times here) only the letter."""
    return sorted(re.sub(r'^(.)\1{63}\.', r'\1.', path.name) for path in Path(folder).iterdir())


def test_the_ones_not_used_for_longest_go(folder, monkeypatch):
    """#873: over the limit down to the lower mark; a picture that was read counts as used; the new one stays."""
    monkeypatch.setattr(cache, 'LIMIT_BYTES', 40)
    monkeypatch.setattr(cache, 'KEPT_BYTES', 30)
    for age, key in enumerate('dcba', start=1):
        cache.put(key * 64, bytes(10))
        os.utime(folder / f'{key * 64}.jpg', (time.time() - age * 100,) * 2)
    assert _names(folder) == ['a.jpg', 'b.jpg', 'c.jpg', 'd.jpg']
    assert cache.get('a' * 64) == bytes(10)  # the oldest until now
    cache.put('e' * 64, bytes(10))
    assert _names(folder) == ['a.jpg', 'd.jpg', 'e.jpg']
    cache.put('f' * 64, bytes(100))
    assert _names(folder) == ['f.jpg']


def test_only_its_own_pictures_go(folder, monkeypatch):
    """#873: another .jpg in the folder is neither counted nor removed."""
    monkeypatch.setattr(cache, 'LIMIT_BYTES', 15)
    monkeypatch.setattr(cache, 'KEPT_BYTES', 10)
    folder.mkdir()
    (folder / 'holiday.jpg').write_bytes(bytes(1000))
    os.utime(folder / 'holiday.jpg', (1, 1))
    cache.put('a' * 64, bytes(10))
    assert _names(folder) == ['a.jpg', 'holiday.jpg']
    os.utime(folder / f"{'a' * 64}.jpg", (2, 2))
    cache.put('b' * 64, bytes(10))
    assert _names(folder) == ['b.jpg', 'holiday.jpg']


def test_a_picture_that_cannot_be_marked_as_used(folder, mocker):
    """#873: what was read is given all the same."""
    cache.put('a' * 64, b'x')
    mocker.patch.object(cache.os, 'utime', side_effect=PermissionError(13, 'busy'))
    assert cache.get('a' * 64) == b'x'


def test_leftovers_of_a_stopped_manager_go(folder):
    """#873: a half-written file after an hour, not one that is being written; other files are left alone."""
    folder.mkdir()
    for name, age in (('old.part', 7200), ('new.part', 0), ('notes.txt', 7200)):
        (folder / name).write_bytes(b'x')
        os.utime(folder / name, (time.time() - age,) * 2)
    cache.put('a' * 64, b'x')
    assert _names(folder) == ['a.jpg', 'new.part', 'notes.txt']


def test_a_disk_that_is_full_leaves_nothing(folder, mocker):
    """#873: no half picture under its name and no temporary file."""
    mocker.patch.object(cache.os, 'replace', side_effect=OSError('No space left'))
    cache.put('a' * 64, b'x')
    assert _names(folder) == []


def test_who_waited_for_the_same_picture_finds_it_made(stored, monkeypatch, mocker):
    """#873: two ask for the same one at once: it is made once."""
    make = mocker.spy(large_pictures, '_make')
    file, asked, found = stored(Image.new('RGB', (40, 40))), threading.Event(), []
    real_get = cache.get

    def get(key):
        data = real_get(key)
        asked.set()
        return data
    monkeypatch.setattr(cache, 'get', get)
    other = threading.Thread(target=lambda: found.append(large_pictures.picture_of(file)))
    with large_pictures._my_turn():
        other.start()
        assert asked.wait(5)  # it looked and found nothing
        made = large_pictures._make(file)
        cache.put(*made)
    other.join(5)
    assert found == [made] and make.call_count == 1


def test_no_long_queue(stored, monkeypatch):
    """#873: a wait that takes too long, and one more than may wait, end as busy; a made picture needs no turn."""
    ready, file = stored(Image.new('RGB', (40, 40)), 'ready.png'), stored(Image.new('RGB', (40, 40)))
    made = large_pictures.picture_of(ready)
    with large_pictures._my_turn():
        assert large_pictures.picture_of(ready) == made
        monkeypatch.setattr(large_pictures, 'WAIT_SECONDS', 0.01)
        with pytest.raises(large_pictures.Busy):
            large_pictures.picture_of(file)
        monkeypatch.setattr(large_pictures, 'WAIT_SECONDS', 30)
        for _place in range(large_pictures.MAX_WAITING):
            assert large_pictures._waiting.acquire(blocking=False)
        try:
            with pytest.raises(large_pictures.Busy):  # at once, not after 30 seconds
                large_pictures.picture_of(file)
        finally:
            large_pictures._waiting.release(large_pictures.MAX_WAITING)
    assert large_pictures.picture_of(file)

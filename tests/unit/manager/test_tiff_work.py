# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for the limit on the work a TIFF may cause (#896); the files are made by hand."""

import io
import struct
import zlib

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from workers import picture_work
from workers.picture_work import tiff
from workers.views import upload_helpers

W, H = 64, 48
TIFF_PIECES = 'the TIFF is cut into far too many pieces'
TIFF_UNCLEAR = 'the TIFF does not say clearly where its picture is'
TIFF_BESIDE = 'the TIFF has far too much beside its picture'


class _Tiff:
    """A grey 8-bit TIFF with one row in each strip, made by hand; ``size`` numbers follow ``II`` and the kind."""

    def __init__(self, big=False, order='<'):
        self.order, self.big = order, big
        self.entry, self.count, self.place = ('HHQQ', 'Q', 'Q') if big else ('HHLL', 'H', 'L')
        self.data = bytearray(16 if big else 8)

    def add(self, data):
        self.data += data
        return len(self.data) - len(data)

    def longs(self, *values):
        return self.add(struct.pack(f'{self.order}{len(values)}L', *values))

    def directory(self, *entries):
        """Each entry is ``(tag, type, count, value or place)``; returns the place of the directory."""
        rows = []
        for tag, kind, count, value in entries:
            row = struct.pack(self.order + self.entry, tag, kind, count, value)
            if kind == 3 and count == 1 and self.order == '>':
                row = row[:-4] + struct.pack('>HH', value, 0)
            rows.append(row)
        return self.add(struct.pack(self.order + self.count, len(rows)) + b''.join(rows) + bytes(8))

    def file(self, *more, rows_per_strip=1, places=None):
        pixels = self.add(bytes(range(W)) * H)
        places = places or [pixels + W * rows_per_strip * strip for strip in range(-(-H // rows_per_strip))]
        first = self.directory(
            (256, 3, 1, W), (257, 3, 1, H), (258, 3, 1, 8), (259, 3, 1, 1), (262, 3, 1, 1),
            (273, 4, len(places), self.longs(*places)), (277, 3, 1, 1), (278, 3, 1, rows_per_strip), *more)
        mark = b'II' if self.order == '<' else b'MM'
        head = struct.pack(self.order + 'HHHQ', 43, 8, 0, first) if self.big else struct.pack(self.order + 'HL', 42, first)
        return mark + head + bytes(self.data[2 + len(head):])


def _packed(lengths, *more, strips=40, before=(), places=4):
    """A deflate TIFF whose ``strips`` all lie in the same place; ``lengths`` is ``(type, count, value or place)``.

    ``before`` are entries in front of the places, and ``places`` is the type of these.
    """
    file = _Tiff()
    data = zlib.compress(bytes(W * 2))
    place = file.add(data.ljust(1000, b'\0'))
    if lengths is None:
        lengths = 4, strips, file.longs(*[1000] * strips)
    first = file.directory(
        (256, 3, 1, W), (257, 3, 1, strips * 2), (258, 3, 1, 8), (259, 3, 1, 8), (262, 3, 1, 1), *before,
        (273, places, strips, file.longs(*[place] * strips) if strips > 1 else place), (277, 3, 1, 1), (278, 3, 1, 2),
        *([(279, *lengths)] if lengths else []), *more)
    return b'II' + struct.pack('<HL', 42, first) + bytes(file.data[8:])


def _refusal(data):
    """Why ``data`` is refused; ``None`` when it is opened and all of it can be read."""
    try:
        with picture_work.open_picture(io.BytesIO(data), ('PNG', 'TIFF')) as image:
            picture_work.check(image)
            image.load()
    except picture_work.Refused as reason:
        return str(reason)
    return None


@pytest.mark.parametrize('data', [
    pytest.param(_Tiff().file(), id='tiff-one-row-strips'),
    pytest.param(_Tiff(order='>').file(), id='tiff-big-endian'),
    pytest.param(_Tiff(big=True).file(), id='bigtiff'),
])
def test_an_ordinary_file_passes(data):
    """#896: one row in each strip."""
    assert _refusal(data) is None


def test_a_tiff_in_tiles_with_camera_data():
    """#896: 16 x 16 tiles, a transfer curve of 3 x 65536 numbers, and EXIF and GPS directories."""
    file = _Tiff()
    exif = file.directory((33434, 5, 1, file.longs(1, 50)), (37500, 7, 60_000, file.add(bytes(60_000))))
    gps = file.directory((1, 2, 2, ord('N')))
    curve = file.add(bytes(2 * 3 * 65536))
    pixels = file.add(bytes(W * H))
    places = file.longs(*(pixels + 256 * tile for tile in range(12)))
    first = file.directory(
        (256, 3, 1, W), (257, 3, 1, H), (258, 3, 1, 8), (259, 3, 1, 1), (262, 3, 1, 1), (277, 3, 1, 1),
        (301, 3, 3 * 65536, curve), (322, 3, 1, 16), (323, 3, 1, 16), (324, 4, 12, places),
        (34665, 4, 1, exif), (34853, 4, 1, gps))
    assert _refusal(b'II' + struct.pack('<HL', 42, first) + bytes(file.data[8:])) is None


@pytest.mark.parametrize('compression', ['tiff_lzw', 'tiff_adobe_deflate', 'tiff_deflate', 'packbits', 'lzma'])
def test_an_ordinary_packed_tiff(compression):
    """#896: many strips, each packed for itself."""
    noise = Image.effect_noise((200, 300), 80).convert('RGB')
    data = io.BytesIO()
    noise.save(data, 'TIFF', compression=compression, strip_size=200 * 3 * 4)
    with Image.open(data) as image:
        assert len(image.tag_v2[279]) == 75
    assert _refusal(data.getvalue()) is None


@pytest.mark.parametrize('data, reason', [
    pytest.param(_packed(None), 'the parts of the TIFF read its file again and again', id='one-place'),
    pytest.param(_packed(()), TIFF_UNCLEAR, id='no-lengths'),
    pytest.param(_packed((4, 1, 1000)), TIFF_UNCLEAR, id='too-few-lengths'),
    pytest.param(_packed((11, 1, 1000), strips=1), TIFF_UNCLEAR, id='lengths-no-whole-numbers'),
    pytest.param(_packed(None, before=[(270, 2, 50, 10 ** 6)]), TIFF_UNCLEAR, id='entry-beyond-the-end'),
    pytest.param(_packed(None, before=[(270, 2, 10 ** 6, 8)]), TIFF_UNCLEAR, id='entry-longer-than-the-file'),
    pytest.param(_packed(None, before=[(270, 2, 900, 8), (271, 2, 900, 8)]), TIFF_UNCLEAR, id='two-longer-than-the-file'),
    pytest.param(_packed(None, (324, 4, 1, 8), (325, 4, 1, 9)), TIFF_UNCLEAR, id='strips-and-tiles'),
    pytest.param(_packed(None, places=1), TIFF_UNCLEAR, id='places-as-bytes'),
    pytest.param(_packed((), strips=1), None, id='one-strip-without-length'),
])
def test_the_parts_of_a_packed_tiff(data, reason, mocker):
    """#896: each is unpacked from its own place, so together they may not read more than twice the file."""
    mocker.patch('PIL.TiffImagePlugin.TiffImageFile.load')
    assert _refusal(data) == reason


def test_wrong_notes_behind_the_places():
    """#896: some cameras and programs write a wrong length for their own notes; Pillow leaves those out."""
    data = zlib.compress(bytes(range(W)) * 2)
    with pytest.warns(UserWarning, match='larger than file'):
        assert _refusal(_packed((4, 1, len(data)), (37500, 7, 10 ** 6, 8), (50000, 4, 9, 10 ** 6), strips=1)) is None


def _with_directory(tag, entries, big=True, kind=4):
    """The camera data in front, at place 16 or 8, which also fits the smallest type of number."""
    file = _Tiff(big=big)
    return file.file((tag, kind, 1, file.directory(*entries)))


def _endless():
    file = _Tiff()
    place = len(file.data)
    return file.file((34665, 4, 1, file.directory((34853, 4, 1, place))))


MANY = [(40000, 3, 1, 1)] * tiff.MAX_ENTRIES


@pytest.mark.parametrize('data, reason', [
    pytest.param(_Tiff(big=True).file(*MANY), TIFF_BESIDE, id='entries-bigtiff'),
    pytest.param(_Tiff().file(*MANY), TIFF_BESIDE, id='entries'),
    pytest.param(_with_directory(34665, [*MANY, (1, 3, 1, 1)]), TIFF_BESIDE, id='entries-of-exif'),
    pytest.param(_with_directory(34665, [*MANY, (1, 3, 1, 1)], kind=6), TIFF_BESIDE, id='entries-of-exif-signed-byte'),
    pytest.param(_Tiff().file((34665, 16, 1, 8)), TIFF_BESIDE, id='place-of-exif-stands-elsewhere'),
    *(pytest.param(_Tiff().file((tag, 4, 1, 1), (tag, 4, 1, 1)), TIFF_UNCLEAR, id=f'{tag}-twice')
      for tag in (259, 273, 279, 324, 325)),
    *(pytest.param(_Tiff().file((tag, 17, 1, 1)), TIFF_UNCLEAR, id=f'{tag}-of-an-unknown-type') for tag in (279, 324, 325)),
    pytest.param(_with_directory(34853, [(2, 5, tiff.MAX_NUMBERS + 1, 16)], big=False), TIFF_BESIDE, id='numbers-of-gps'),
    pytest.param(_Tiff().file((282, 5, tiff.MAX_NUMBERS + 1, 8)), TIFF_BESIDE, id='numbers'),
    pytest.param(_Tiff().file((34675, 7, 33 * 1024 ** 2, 8)), TIFF_BESIDE, id='more-than-32-MiB'),
    pytest.param(_endless(), TIFF_BESIDE, id='directories-that-name-each-other'),
    pytest.param(_Tiff().file((34665, 4, 2, 8)), TIFF_BESIDE, id='two-places-for-exif'),
    pytest.param(_Tiff().file(places=[8] * (tiff.MAX_PARTS + 1)), TIFF_PIECES, id='parts'),
])
def test_a_tiff_with_too_much_in_its_directories(data, reason, mocker):
    """#896: refused before Pillow opens it."""
    opened = mocker.patch.object(picture_work.Image, 'open')
    assert _refusal(data) == reason
    opened.assert_not_called()


def test_parts_that_cover_the_picture_again_and_again():
    """#896: it has no preview, and the upload is accepted."""
    data = _Tiff().file(rows_per_strip=H - 1, places=[8] * 40)
    assert _refusal(data) == 'the parts of the TIFF cover its picture again and again'
    assert upload_helpers.validate_upload(SimpleUploadedFile('out.tif', data)) is None

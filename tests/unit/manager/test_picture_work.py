# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for the limit on the work a PNG, TIFF or BMP may cause (#896); every file is made here."""

import io
import struct
import zlib

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from workers import image_utils, picture_work, tile_images
from workers.parent_status_rules import AssemblyError
from workers.picture_work import png, tiff
from workers.services import sequence_frames
from workers.views import job_output_upload, upload_helpers

W, H = SIZE = (64, 48)
FORMATS = ('PNG', 'JPEG', 'TIFF', 'BMP', 'TGA')
PNG_PIECES = 'the PNG is cut into far too many pieces'
PNG_BESIDE = 'the PNG has far too much beside its picture'
TIFF_PIECES = 'the TIFF is cut into far too many pieces'
TIFF_UNCLEAR = 'the TIFF does not say clearly where its picture is'
TIFF_BESIDE = 'the TIFF has far too much beside its picture'


def _chunk(name, data=b''):
    return struct.pack('>I', len(data)) + name + data + struct.pack('>I', zlib.crc32(name + data))


def _png(front=b'', between=b'', behind=b'', piece=1000):
    """A 16-bit colour PNG with chunks before, in and behind its picture data."""
    data = zlib.compress(b''.join(b'\0' + bytes((x * y) % 256 for x in range(W * 6)) for y in range(H)))
    pieces = b''.join(_chunk(b'IDAT', data[start:start + piece]) for start in range(0, len(data), piece))
    return (b'\x89PNG\r\n\x1a\n' + _chunk(b'IHDR', struct.pack('>IIBBBBB', W, H, 16, 2, 0, 0, 0)) + front + pieces
            + between + _chunk(b'IDAT') + behind + _chunk(b'IEND'))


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


def _packed(lengths, *more, strips=40):
    """A deflate TIFF whose ``strips`` all lie in the same place; ``lengths`` is ``(type, count, value or place)``."""
    file = _Tiff()
    data = zlib.compress(bytes(W * 2))
    place = file.add(data.ljust(1000, b'\0'))
    if lengths is None:
        lengths = 4, strips, file.longs(*[1000] * strips)
    first = file.directory(
        (256, 3, 1, W), (257, 3, 1, strips * 2), (258, 3, 1, 8), (259, 3, 1, 8), (262, 3, 1, 1),
        (273, 4, strips, file.longs(*[place] * strips) if strips > 1 else place), (277, 3, 1, 1), (278, 3, 1, 2),
        *([(279, *lengths)] if lengths else []), *more)
    return b'II' + struct.pack('<HL', 42, first) + bytes(file.data[8:])


def _saved(format, image=None, **options):
    data = io.BytesIO()
    (image or Image.linear_gradient('L').resize(SIZE).convert('RGB')).save(data, format, **options)
    return data.getvalue()


def _refusal(data):
    """Why ``data`` is refused; ``None`` when it is opened and all of it can be read."""
    try:
        with picture_work.open_picture(io.BytesIO(data), FORMATS) as image:
            picture_work.check(image)
            image.load()
    except picture_work.Refused as reason:
        return str(reason)
    return None


NOTES = b''.join(_chunk(b'tEXt', b'note%d\0value' % number) for number in range(1000))
PROFILE = _chunk(b'iCCP', b'x\0\0' + zlib.compress(bytes(1024 ** 2), 0))


@pytest.mark.parametrize('data', [
    pytest.param(_png(PROFILE + NOTES, behind=NOTES[:900]), id='png-profile-and-1000-notes'),
    pytest.param(_png(piece=1), id='png-one-byte-pieces'),
    pytest.param(_saved('PNG', save_all=True, append_images=[Image.new('RGB', SIZE)] * 3), id='png-animated'),
    pytest.param(_Tiff().file(), id='tiff-one-row-strips'),
    pytest.param(_Tiff(order='>').file(), id='tiff-big-endian'),
    pytest.param(_Tiff(big=True).file(), id='bigtiff'),
    pytest.param(_saved('TIFF', compression='tiff_lzw', icc_profile=bytes(4_000_000)), id='tiff-large-profile'),
    pytest.param(_saved('TIFF', save_all=True, append_images=[Image.new('RGB', SIZE)] * 20), id='tiff-pages'),
    pytest.param(_saved('BMP'), id='bmp'),
    pytest.param(_saved('TGA', compression='tga_rle'), id='tga'),
])
def test_an_ordinary_file_passes(data):
    """#896: and its pixels can be read."""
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
    data = _saved('TIFF', noise, compression=compression, strip_size=200 * 3 * 4)
    with Image.open(io.BytesIO(data)) as image:
        assert len(image.tag_v2[279]) == 75
    assert _refusal(data) is None


@pytest.mark.parametrize('data, reason', [
    pytest.param(_packed(None), 'the parts of the TIFF read its file again and again', id='one-place'),
    pytest.param(_packed(()), TIFF_UNCLEAR, id='no-lengths'),
    pytest.param(_packed((4, 1, 1000)), TIFF_UNCLEAR, id='too-few-lengths'),
    pytest.param(_packed((11, 1, 1000), strips=1), TIFF_UNCLEAR, id='lengths-no-whole-numbers'),
    pytest.param(_packed((), strips=1), None, id='one-strip-without-length'),
])
def test_the_parts_of_a_packed_tiff(data, reason, mocker):
    """#896: each is unpacked from its own place, so together they may not read more than twice the file."""
    mocker.patch('PIL.TiffImagePlugin.TiffImageFile.load')
    assert _refusal(data) == reason


@pytest.mark.parametrize('data, reason', [
    pytest.param(_png(_chunk(b'aaAa') * png.MAX_OTHER_CHUNKS), PNG_BESIDE, id='chunks-before'),
    pytest.param(_png(behind=_chunk(b'aaAa') * png.MAX_OTHER_CHUNKS), PNG_BESIDE, id='chunks-behind'),
    pytest.param(_png(between=_chunk(b'aaAa') * png.MAX_OTHER_CHUNKS), PNG_BESIDE, id='chunks-between'),
    pytest.param(_png(_chunk(b'iCCP', b'x\0\0') * (png.MAX_PACKED_CHUNKS + 1)), PNG_BESIDE, id='packed'),
    pytest.param(_png(struct.pack('>I', 33 * 1024 ** 2) + b'aaAa'), PNG_BESIDE, id='more-than-32-MiB'),
    pytest.param(_png(between=_chunk(b'IDAT') * (png.MAX_DATA_CHUNKS + 500)), PNG_PIECES, id='pieces'),
])
def test_a_png_with_too_many_chunks(data, reason, mocker):
    """#896: refused before Pillow opens it, wherever in the file they are."""
    opened = mocker.patch.object(picture_work.Image, 'open')
    assert _refusal(data) == reason
    opened.assert_not_called()


def test_large_pieces_of_a_png_have_no_fixed_number(monkeypatch):
    """#896: beyond the first ones each needs 4 KiB of file, so 8 KiB pieces pass in a picture of any size."""
    monkeypatch.setattr(png, 'MAX_DATA_CHUNKS', 10)
    assert _refusal(_png(behind=_chunk(b'IDAT', bytes(8192)) * 100)) is None
    assert _refusal(_png(behind=_chunk(b'IDAT', bytes(2048)) * 100)) == PNG_PIECES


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


@pytest.mark.parametrize('data', [
    pytest.param(b'II\x2a\0', id='tiff-mark-only'),
    pytest.param(b'II\x2a\0' + struct.pack('<L', 10 ** 6) + bytes(20), id='tiff-directory-behind-the-end'),
    pytest.param(b'II\x2b\0\x08\0\0\0' + b'\xff' * 8, id='bigtiff-directory-nowhere'),
    pytest.param(b'II\x2a\0' + struct.pack('<LH', 8, 50) + bytes(20), id='tiff-entries-cut'),
    pytest.param(_png()[:60], id='png-data-cut'),
    pytest.param(b'\x89PNG\r\n\x1a\n', id='png-mark-only'),
])
def test_a_cut_file_is_left_to_the_reader(data, mocker):
    """#896: a broken file is no large one: Pillow says what is wrong with it."""
    opened = mocker.patch.object(picture_work.Image, 'open')
    picture_work.open_picture(io.BytesIO(data), FORMATS)
    opened.assert_called_once()


COVERED = _Tiff().file(rows_per_strip=H - 1, places=[8] * 40)
PACKED = b'BM' + struct.pack('<LLLLLLHHLLLLLL', 0, 0, 1078, 40, W, H, 1, 8, 1, 0, 0, 0, 256, 0) + bytes(1024) + b'\0\1'
LONG_HEADER = b'BM' + bytes(12) + struct.pack('<L', 10 ** 9) + bytes(100)


@pytest.mark.parametrize('data, reason, message', [
    pytest.param(COVERED, 'the parts of the TIFF cover its picture again and again', None, id='tiff-covered-20-times'),
    pytest.param(PACKED, 'the BMP is packed', None, id='bmp-unpacked-byte-by-byte'),
    pytest.param(LONG_HEADER, 'the BMP has far too long a header', 'Uploaded file is not a valid image.', id='bmp-header'),
    pytest.param(_png(NOTES * 3), PNG_BESIDE, 'Uploaded file is not a valid image.', id='png'),
])
def test_the_upload(data, reason, message, mocker):
    """#896: only what is slow to open is refused at the upload, with the reason in the log; else the result is kept."""
    log = mocker.patch.object(upload_helpers, 'logger')
    assert _refusal(data) == reason
    assert upload_helpers.validate_upload(SimpleUploadedFile('out.png', data)) == message
    assert [str(call.args[-1]) for call in log.warning.call_args_list] == ([reason] if message else [])


def test_a_frame_of_a_sequence(mocker):
    """#896: the check of a frame goes the same way."""
    log = mocker.patch.object(sequence_frames, 'logger')
    sequence_frames.check_frame_file(SimpleUploadedFile('f.png', _png(NOTES)), 'png', SIZE)
    with pytest.raises(sequence_frames.FrameRefused, match='not a valid PNG'):
        sequence_frames.check_frame_file(SimpleUploadedFile('f.png', _png(NOTES * 3)), 'png', SIZE)
    assert str(log.warning.call_args.args[-1]) == PNG_BESIDE


def test_a_small_preview_from_a_worker(mocker):
    """#896: left out, and the output goes on without it."""
    log = mocker.patch.object(job_output_upload, 'logger')
    job = mocker.Mock(id=7)
    assert job_output_upload.store_worker_thumbnail(job, SimpleUploadedFile('t.png', _png(NOTES * 3))) is None
    job.thumbnail.save.assert_not_called()
    assert str(log.warning.call_args.args[-1]) == PNG_BESIDE


def test_a_stored_result(tmp_path, mocker):
    """#896: no preview and one line in the log; as a tile it is not joined."""
    path, log = tmp_path / 'tile.png', mocker.patch.object(image_utils, 'logger')
    field = mocker.Mock(open=lambda mode: open(path, mode))
    field.name = 'tile.png'
    edges = [0, W], [0, H]
    path.write_bytes(_png(NOTES))
    assert image_utils.generate_thumbnail(field) is not None
    tile_images.read_tile(path, (0, 0), edges).close()
    path.write_bytes(_png(NOTES * 3))
    assert image_utils.generate_thumbnail(field) is None
    text, *values = log.warning.call_args.args
    assert text % tuple(values) == f'No thumbnail for tile.png: {PNG_BESIDE}.'
    with pytest.raises(AssemblyError, match=r'^The image of tile 0, 0 could not be read\.$'):
        tile_images.read_tile(path, (0, 0), edges)

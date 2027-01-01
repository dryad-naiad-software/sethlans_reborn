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
from workers.picture_work import png
from workers.services import sequence_frames
from workers.views import job_output_upload, upload_helpers

W, H = SIZE = (64, 48)
FORMATS = ('PNG', 'JPEG', 'TIFF', 'BMP', 'TGA')
PNG_PIECES = 'the PNG is cut into far too many pieces'
PNG_BESIDE = 'the PNG has far too much beside its picture'


def _chunk(name, data=b''):
    return struct.pack('>I', len(data)) + name + data + struct.pack('>I', zlib.crc32(name + data))


def _png(front=b'', between=b'', behind=b'', piece=1000):
    """A 16-bit colour PNG with chunks before, in and behind its picture data."""
    data = zlib.compress(b''.join(b'\0' + bytes((x * y) % 256 for x in range(W * 6)) for y in range(H)))
    pieces = b''.join(_chunk(b'IDAT', data[start:start + piece]) for start in range(0, len(data), piece))
    return (b'\x89PNG\r\n\x1a\n' + _chunk(b'IHDR', struct.pack('>IIBBBBB', W, H, 16, 2, 0, 0, 0)) + front + pieces
            + between + _chunk(b'IDAT') + behind + _chunk(b'IEND'))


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
    pytest.param(_saved('TIFF', compression='tiff_lzw', icc_profile=bytes(4_000_000)), id='tiff-large-profile'),
    pytest.param(_saved('TIFF', save_all=True, append_images=[Image.new('RGB', SIZE)] * 20), id='tiff-pages'),
    pytest.param(_saved('BMP'), id='bmp'),
    pytest.param(_saved('TGA', compression='tga_rle'), id='tga'),
])
def test_an_ordinary_file_passes(data):
    """#896: and its pixels can be read."""
    assert _refusal(data) is None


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


PACKED = b'BM' + struct.pack('<LLLLLLHHLLLLLL', 0, 0, 1078, 40, W, H, 1, 8, 1, 0, 0, 0, 256, 0) + bytes(1024) + b'\0\1'
LONG_HEADER = b'BM' + bytes(12) + struct.pack('<L', 10 ** 9) + bytes(100)


@pytest.mark.parametrize('data, reason, message', [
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

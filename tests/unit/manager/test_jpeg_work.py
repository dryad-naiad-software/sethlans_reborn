# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for the limit on the work an uploaded JPEG may cause (#891); every file is made here."""

import io
import struct

import pytest
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models.fields.files import FieldFile
from PIL import Image

from workers import image_utils, picture_work, tile_images
from workers.models import Job
from workers.parent_status_rules import AssemblyError
from workers.picture_work import jpeg
from workers.services import large_pictures
from workers.views import upload_helpers

SIZE = (64, 48)


def _file(mode='RGB', size=SIZE, format='JPEG', **options):
    data = io.BytesIO()
    Image.linear_gradient('L').resize(size).convert(mode).save(data, format, **options)
    return data.getvalue()


def _segment(marker, body):
    return bytes([0xFF, marker]) + struct.pack('>H', len(body) + 2) + body


# A scan of the first channel that changes nothing.
EMPTY_SCAN = _segment(0xDA, bytes([1, 1, 0, 1, 63, 0]))


def _with_scans(number):
    """A progressive grey picture with ``number`` scans in all; it has 6 of its own."""
    return _file('L', progressive=True)[:-2] + EMPTY_SCAN * (number - 6) + b'\xff\xd9'


def _before_the_picture(added, data=None):
    data = data or _file()
    return data[:2] + added + data[2:]


def _refusal(data):
    try:
        with picture_work.open_picture(io.BytesIO(data), ('JPEG', 'TIFF', 'PNG')) as image:
            picture_work.check(image)
    except picture_work.Refused as reason:
        return str(reason)
    return None


@pytest.mark.parametrize('data, scans', [
    pytest.param(_file(), 1, id='plain'),
    pytest.param(_file('L', progressive=True), 6, id='progressive-grey'),
    pytest.param(_file(progressive=True, quality=100, subsampling=0), 10, id='progressive-colour'),
    pytest.param(_file('CMYK', progressive=True), 18, id='progressive-cmyk'),
    # A preview inside the file, itself progressive, and a colour profile in several parts.
    pytest.param(_file('CMYK', progressive=True, exif=b'Exif\0\0' + _file(progressive=True), icc_profile=bytes(200_000)),
                 28, id='with-a-preview'),
    pytest.param(_file(format='MPO', save_all=True, append_images=[Image.new('RGB', SIZE)] * 2), 3, id='three-pictures'),
    pytest.param(_file(comment=b'x' * 60_000), 1, id='with-a-comment'),
    pytest.param(_with_scans(jpeg.MAX_SCANS), jpeg.MAX_SCANS, id='at-the-limit'),
])
def test_an_ordinary_file_passes(data, scans):
    """#891: and it can still be read afterwards."""
    assert data.count(b'\xff\xda') == scans
    with picture_work.open_picture(io.BytesIO(data), ('JPEG',)) as image:
        picture_work.check(image)
        image.load()


@pytest.mark.parametrize('data', [
    pytest.param(_with_scans(jpeg.MAX_SCANS + 1), id='one-too-many'),
    pytest.param(_with_scans(40)[:-2], id='no-end-marker'),
    pytest.param(_with_scans(40).replace(EMPTY_SCAN, EMPTY_SCAN + b'\xff\xd0junk\xff\0'), id='restart-marker-and-junk'),
    pytest.param(_with_scans(40).replace(EMPTY_SCAN, b'\xff\xff\xff' + EMPTY_SCAN), id='padded-markers'),
    pytest.param(_with_scans(40).replace(EMPTY_SCAN, _segment(0xFE, b'x') + EMPTY_SCAN), id='comments-between'),
    # A segment that claims the start of the next scan as its own.
    pytest.param(_with_scans(40).replace(EMPTY_SCAN, _segment(0xE5, b'y' * 9)[:-4] + EMPTY_SCAN), id='scans-in-a-segment'),
])
def test_too_many_scans(data):
    """#891: the count cannot be fooled by the structure of the file."""
    assert _refusal(data) == 'the JPEG has more than 32 scans'


def test_a_scan_on_the_edge_of_two_reads(monkeypatch):
    """#891: whatever the size of the pieces the file is read in."""
    monkeypatch.setattr(jpeg, '_CHUNK', 1)
    assert _refusal(_with_scans(33)) and _refusal(_with_scans(32)) is None


def test_more_data_than_the_picture_can_need(monkeypatch):
    """#891: the decoder's work grows with the data too."""
    monkeypatch.setattr(jpeg, 'METADATA_BYTES', 1000)
    assert _refusal(_file()) is None
    assert _refusal(_file() + bytes(6 * SIZE[0] * SIZE[1] + 1000)) == (
        'the JPEG is far larger than a picture of its size needs')


@pytest.mark.parametrize('data', [
    pytest.param(_file().replace(b'\xff\xc0', b'\xff\xc9'), id='arithmetic'),
    pytest.param(_before_the_picture(_segment(0xE5, b'\xff\xc0'), _file(progressive=True).replace(
        b'\xff\xc2', b'\xff\xca')), id='arithmetic-behind-a-false-header'),
])
def test_an_unusual_coding(data):
    """#891: arithmetic coding makes much work from few bytes."""
    assert _refusal(data) == 'the JPEG is coded in an unusual way'


TOO_MANY = _before_the_picture(_segment(0xFE, b'') * jpeg.MAX_SEGMENTS)
IN_FRONT = 'the JPEG has far too much in front of its picture'


@pytest.mark.parametrize('added', [
    pytest.param(_segment(0xFE, b'') * jpeg.MAX_SEGMENTS, id='comments'),
    pytest.param(b'\xff' * jpeg.MAX_SEGMENTS, id='fill-bytes'),
    pytest.param(b'\xff\xfe\0\2' + bytes(jpeg.MAX_SEGMENTS), id='junk'),
    # The reader knows no length for this marker, so the comments behind it count.
    pytest.param(b'\xff\xf0\xff\xff' + _segment(0xFE, b'') * jpeg.MAX_SEGMENTS, id='hidden-behind-a-length'),
    pytest.param(_segment(0xE5, bytes(65_000)) * 520, id='more-than-32-MiB'),
    pytest.param(_segment(0xE1, b'Exif\0\0' + bytes(65_000)) * 17, id='camera-data'),  # #896
])
def test_too_much_in_front_of_the_picture(added, mocker):
    """#891: refused before Pillow opens it, which is what costs the time."""
    opened = mocker.patch.object(picture_work.Image, 'open')
    assert _refusal(_before_the_picture(added)) == IN_FRONT
    opened.assert_not_called()


def test_a_second_header_of_the_picture():
    """#891: the reader keeps the channels of every one; a JPEG has only one."""
    data = _file()
    start = data.index(b'\xff\xc0')
    header = data[start:start + 2 + int.from_bytes(data[start + 2:start + 4], 'big')]
    assert _refusal(data[:start] + header + data[start:]) == 'the JPEG has more than one header for its picture'


def test_large_metadata_is_ordinary():
    """#891: the largest colour profile, a preview and 12 MiB of XMP in full segments."""
    added = (_segment(0xE2, b'ICC_PROFILE\0' + bytes(65_521)) * 255 + _segment(0xE1, bytes(65_533)) * 200
             + b'\xff' * 20)
    assert _refusal(_before_the_picture(added)) is None


@pytest.mark.parametrize('data, message', [
    pytest.param(TOO_MANY, 'Uploaded file is not a valid image.', id='too-many-segments'),
    pytest.param(_with_scans(4000), None, id='scans-are-no-reason'),
    pytest.param(_file().replace(b'\xff\xc0', b'\xff\xc9'), None, id='nor-is-the-coding'),
])
def test_the_upload_itself(data, message):
    """#891: only what makes opening the file slow refuses an upload; a finished render is never lost for its scans."""
    file = SimpleUploadedFile('out.jpg', data)
    assert upload_helpers.validate_upload(file) == message
    assert message or file.tell() == 0


def test_a_tiff_with_jpeg_data():
    """#891: each strip would have scans of its own; a TIFF as renderers write it passes, and so does a PNG."""
    assert _refusal(_file(format='TIFF', compression='jpeg')) == 'the TIFF holds JPEG data'
    for options in ({'format': 'TIFF'}, {'format': 'TIFF', 'compression': 'tiff_lzw'}, {'format': 'PNG'}):
        assert _refusal(_file(**options)) is None


@pytest.fixture
def stored(tmp_path, settings):
    settings.LARGE_PICTURE_ROOT = tmp_path / 'large'

    def _stored(data):
        (tmp_path / 'out.jpg').write_bytes(data)
        file = FieldFile(Job(), Job._meta.get_field('output_file'), 'out.jpg')
        file.storage = FileSystemStorage(tmp_path)
        return file
    return _stored


@pytest.mark.parametrize('module, make, what', [
    (image_utils, image_utils.generate_thumbnail, 'thumbnail for'),
    (large_pictures, large_pictures.picture_of, 'large picture of'),
])
def test_no_preview_and_one_plain_line(stored, mocker, module, make, what):
    """#891: the pixels are never read; the log says which file and why."""
    assert make(stored(_with_scans(20))) is not None
    log = mocker.patch.object(module, 'logger')
    load = mocker.patch('PIL.ImageFile.ImageFile.load', side_effect=AssertionError)
    assert make(stored(_with_scans(4000))) is None
    load.assert_not_called()
    (level, (text, *values), _options), = log.method_calls
    assert (level, text % tuple(values)) == ('warning', f'No {what} out.jpg: the JPEG has more than 32 scans.')


def test_a_refused_one_is_not_offered_again(stored):
    """#896: its pixels are only looked at when it is asked for; from then on the strip gives no address."""
    file = stored(_with_scans(4000))
    assert large_pictures.can_make(file)
    assert large_pictures.picture_of(file) is None and not large_pictures.can_make(file)
    assert large_pictures.can_make(stored(_with_scans(20)))  # rendered again under the same name


def test_a_stored_file_with_too_much_in_front(stored, mocker):
    """#891: stored before uploads were checked: no small preview, and no large one is offered."""
    log = mocker.patch.object(image_utils, 'logger')
    file = stored(TOO_MANY)
    assert image_utils.generate_thumbnail(file) is None and not large_pictures.can_make(file)
    log.warning.assert_called_once()
    assert str(log.warning.call_args.args[-1]) == IN_FRONT


@pytest.mark.parametrize('data', [_with_scans(4000), TOO_MANY], ids=['scans', 'in-front'])
def test_a_tile(tmp_path, data):
    """#891: it is not joined; the reason of the job is the one of any unreadable tile."""
    path, edges = tmp_path / 'tile.jpg', ([0, SIZE[0]], [0, SIZE[1]])
    path.write_bytes(_with_scans(20))
    tile_images.read_tile(path, (0, 0), edges).close()
    path.write_bytes(data)
    with pytest.raises(AssemblyError, match=r'^The image of tile 0, 0 could not be read\.$'):
        tile_images.read_tile(path, (0, 0), edges)

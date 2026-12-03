# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unsafe scene zips and wrong kinds are refused at upload, with nothing left
on disk (Blender scenes SC-UP-1, SC-UP-4, SC-ZIP-2, test 11, AC-3), including
a `.blend` path longer than the 1,024-character ``blend_path`` column
(review D-B1 / security M4).
"""
import io
import stat
import unicodedata
import zipfile

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from workers.constants_scene import BLEND_PATH_TOO_LONG, NO_BLEND_IN_ZIP, TOO_MANY_BLENDS, WRONG_MAGIC
from workers.models import Asset

from .scene_helpers import ASSETS_URL, STUB_BLEND, files_under

pytestmark = pytest.mark.django_db


def _zip(entries, compression=zipfile.ZIP_DEFLATED):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression) as zf:
        for info, data in entries:
            zf.writestr(info, data)
    return buffer.getvalue()


def _info(name, *, mode=None):
    info = zipfile.ZipInfo(name)
    info.compress_type = zipfile.ZIP_DEFLATED
    if mode is not None:
        info.external_attr = mode << 16
    return info


def _encrypted(data):
    """``data`` with the encryption bit set in every local and central header (``writestr`` clears it)."""
    raw = bytearray(data)
    for signature, offset in ((b'PK\x03\x04', 6), (b'PK\x01\x02', 8)):
        start = raw.find(signature)
        while start >= 0:
            raw[start + offset] |= 0x1
            start = raw.find(signature, start + 4)
    return bytes(raw)


NFC = unicodedata.normalize('NFC', 'Caf\u00e9.blend')
NFD = unicodedata.normalize('NFD', NFC)

# D-B1: six 200-character folders keep every component under 255 but the path over 1,024.
DEEP_BLEND = '/'.join(['d' * 200] * 6) + '/a.blend'

REFUSED = {
    'traversal': ('scene.zip', _zip([(_info('../x.blend'), STUB_BLEND)]), "Unsafe zip: "),
    'symlink entry': ('scene.zip', _zip([(_info('a.blend'), STUB_BLEND),
                                        (_info('link', mode=stat.S_IFLNK | 0o777), b'a.blend')]), 'Unsafe zip: '),
    'encrypted entry': ('scene.zip', _encrypted(_zip([(_info('a.blend'), STUB_BLEND)])), 'Unsafe zip: '),
    'ratio bomb': ('scene.zip', _zip([(_info('a.blend'), STUB_BLEND), (_info('big.bin'), b'\0' * (4 << 20))]),
                   'Unsafe zip: '),
    'NFC duplicate': ('scene.zip', _zip([(_info(NFC), STUB_BLEND), (_info(NFD), STUB_BLEND)]), 'Unsafe zip: '),
    'zip bytes named .blend': ('scene.blend', _zip([(_info('a.blend'), STUB_BLEND)]), WRONG_MAGIC),
    'no .blend': ('scene.zip', _zip([(_info('tex/a.png'), b'png')]), NO_BLEND_IN_ZIP),
    'over 100 .blend files': ('scene.zip', _zip([(_info(f'b{n:03d}.blend'), b'x') for n in range(101)]),
                              TOO_MANY_BLENDS),
    'only .blend path over 1024 (D-B1)': ('scene.zip', _zip([(_info(DEEP_BLEND), STUB_BLEND)]), BLEND_PATH_TOO_LONG),
    'one of two .blend paths over 1024 (D-B1)': ('scene.zip', _zip([(_info('a.blend'), STUB_BLEND),
                                                                    (_info(DEEP_BLEND), STUB_BLEND)]),
                                                 BLEND_PATH_TOO_LONG),
}


@pytest.mark.parametrize('name, data, message', list(REFUSED.values()), ids=list(REFUSED))
def test_each_refusal_is_400_and_leaves_nothing(csrf_client, project, scene_roots, name, data, message):
    """SC-UP-4, SC-ZIP-2, AC-3, D-B1: 400 under ``blend_file``; no row, nothing under SCENE_ROOT or upload-tmp/."""
    resp = csrf_client.post(ASSETS_URL, {
        'name': 'Refused', 'project': str(project.pk),
        'blend_file': SimpleUploadedFile(name, data, content_type='application/zip'),
    }, format='multipart')
    assert resp.status_code == 400, resp.data
    assert list(resp.data) == ['blend_file'] and len(resp.data['blend_file']) == 1
    assert str(resp.data['blend_file'][0]).startswith(message)
    assert not Asset.objects.filter(name='Refused').exists()
    assert files_under(scene_roots[0]) == []
    assert files_under(scene_roots[1]) == []

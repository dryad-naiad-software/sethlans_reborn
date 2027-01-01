# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The names of graphics cards on Linux from their driver's files (#893), read from memory on every OS."""
import io
import posixpath

import pytest

from sethlans_worker_agent.cards import inventory, linux_names, os_probe_linux
from sethlans_worker_agent.cards.linux_names import AMD, NVIDIA, driver_name
from sethlans_worker_agent.cards.os_probe import OsCard

INFORMATION = '/proc/driver/nvidia/gpus/0000:01:00.0/information'
AMD_IDS = '/usr/share/libdrm/amdgpu.ids'
MODEL = 'Model: \t\t NVIDIA GeForce RTX 5080\nIRQ:   \t\t 120\nBus Location: \t 0000:01:00.0\n'
IDS = ('# List of AMDGPU IDs\n#\n# Syntax:\n# device_id,\trevision_id,\tproduct_name\n1.0.0\n'
       '744C,\tC8,\tAMD Radeon RX 7900 XTX\n'
       '744C,\tCC,\tAMD Radeon RX 7900 XT\n'
       '\t1DA2,\tE471,\tBoard Name RX 7900 XT\n'
       '744C,\tCE,\tAMD Radeon RX 7900 GRE\n'
       '744C,\tCF,\tAMD Radeon RX 7900M\n')


@pytest.fixture
def files(monkeypatch):
    """``{path: text}``, all that can be opened; ``files.opened`` lists every try."""
    class Files(dict):
        opened = []

    found = Files()
    found.opened = []

    def fake_open(path, mode):
        found.opened.append(path.replace('\\', '/'))
        if found.opened[-1] not in found:
            raise FileNotFoundError(path)
        return io.BytesIO(found[found.opened[-1]].encode('utf-8'))

    monkeypatch.setattr(linux_names, 'open', fake_open, raising=False)
    linux_names.reset_for_tests()
    yield found
    linux_names.reset_for_tests()


def test_nvidia_names_the_card_itself_and_is_asked_once(files):
    """#893: the ``Model:`` line, read once."""
    files[INFORMATION] = MODEL
    assert [driver_name('0000:01:00.0', NVIDIA, 0x2C02) for _ in range(2)] == ['NVIDIA GeForce RTX 5080'] * 2
    assert files.opened == [INFORMATION]


@pytest.mark.parametrize('text', [
    None, '', 'Model: \t\t Unknown\n', 'Model:\n', 'no such line', '\x00\ufffd', MODEL + 'x' * linux_names.INFORMATION_CAP,
], ids=['missing', 'empty', 'unknown', 'no-name', 'no-line', 'odd', 'too-large'])
def test_nvidia_without_a_usable_name(files, text):
    """#893: no name now; the file is asked again, for a driver that is loaded later."""
    if text is not None:
        files[INFORMATION] = text
    assert driver_name('0000:01:00.0', NVIDIA, 0x2C02) == ''
    files[INFORMATION] = MODEL
    assert driver_name('0000:01:00.0', NVIDIA, 0x2C02) == 'NVIDIA GeForce RTX 5080'


@pytest.mark.parametrize('device, revision, board, name', [
    (0x744C, 0xC8, (None, None), 'AMD Radeon RX 7900 XTX'),
    (0x744C, 0xCC, (0x1002, 0x0E3B), 'AMD Radeon RX 7900 XT'),
    (0x744C, 0xCC, (0x1DA2, 0xE471), 'Board Name RX 7900 XT'),
    (0x744C, 0xC8, (0x1DA2, 0xE471), 'AMD Radeon RX 7900 XTX'),
    (0x744C, 0x01, (None, None), ''),
    (0x744C, None, (None, None), ''),
    (0x13C0, 0xE5, (None, None), ''),
], ids=['xtx', 'xt', 'board', 'board-of-another', 'other-revision', 'no-revision', 'not-listed'])
def test_amd_by_device_and_revision(files, device, revision, board, name):
    """#893: one device id covers several models, so without the revision there is no name."""
    files[AMD_IDS] = IDS
    assert driver_name('0000:03:00.0', AMD, device, revision, board) == name


@pytest.mark.parametrize('text', ['', '\x00\n,\n,,\n', '744C, CC\n', '744C, CC, \n', 'zz, CC, Name\n\t744C, CC, Name\n',
                                  IDS + '#' * linux_names.IDS_CAP],
                         ids=['empty', 'odd', 'short', 'nameless', 'no-hex', 'too-large'])
def test_amd_with_an_unusable_file_uses_the_other_place(files, text):
    """#893: an odd file gives no name and no error; the list of the driver package comes next."""
    files[AMD_IDS] = text
    assert driver_name('0000:03:00.0', AMD, 0x744C, 0xCC) == ''
    files['/opt/amdgpu/share/libdrm/amdgpu.ids'] = '744c, cc, From the package\n'
    assert driver_name('0000:03:00.0', AMD, 0x744C, 0xCC) == 'From the package'


def test_an_error_is_no_name(files, monkeypatch):
    """#893: whatever goes wrong, the card stays; other makes read no file."""
    def broken(*_args):
        raise ValueError('broken')
    monkeypatch.setattr(linux_names, '_read', broken)
    assert driver_name('0000:01:00.0', NVIDIA, 0x2C02) == driver_name('0000:01:00.0', AMD, 0x744C, 0xCC) == ''
    assert driver_name('0000:01:00.0', 0x8086, 0x56A0, 0x08) == '' and files.opened == []


@pytest.mark.parametrize('product, name, stand_in', [
    ('From the card', 'From the card', False), (None, 'Board Name RX 7900 XT', False)])
def test_the_probe_takes_the_name_of_the_card_then_of_the_driver(files, monkeypatch, product, name, stand_in):
    """#893: with the ids as sysfs gives them (``0xcc`` against ``CC``)."""
    files[AMD_IDS] = IDS
    sysfs = {'class': '0x030000', 'vendor': '0x1002', 'device': '0x744c', 'revision': '0xcc',
             'subsystem_vendor': '0x1da2', 'subsystem_device': '0xe471', 'product_name': product}
    monkeypatch.setattr(os_probe_linux, 'read_text', lambda path: sysfs.get(posixpath.basename(path.replace('\\', '/'))))
    monkeypatch.setattr(os_probe_linux.os.path, 'realpath', lambda path: path)
    card = os_probe_linux._card('/sys/devices/0000:03:00.0', '/sys/devices/', '/')
    assert (card.name, card.stand_in_name) == (name, stand_in)


@pytest.mark.parametrize('stand_in, blenders, shown', [
    (True, 'Intel Arc A770 Graphics (Display)', 'Intel Arc A770 Graphics'),
    (True, None, 'Intel GPU 8086:56a0'),
    (False, 'Blender says', 'Intel GPU 8086:56a0'),
], ids=['blender-knows', 'no-name-anywhere', 'real-name'])
def test_blenders_name_replaces_only_a_stand_in(stand_in, blenders, shown):
    """#893: found by the address, without the mark Blender adds for a screen."""
    os_card = OsCard(key='pci:0000:03:00.0', name='Intel GPU 8086:56a0', vendor_id=0x8086, stand_in_name=stand_in)
    record = {'id': 'ONEAPI_x_0000:03:00', 'type': 'ONEAPI', 'name': blenders}
    [card] = inventory.build((os_card,), [record], '4.5.1', 'linux').cards
    assert card.name == shown and card.blender == ('ONEAPI_x_0000:03:00', 'ONEAPI')

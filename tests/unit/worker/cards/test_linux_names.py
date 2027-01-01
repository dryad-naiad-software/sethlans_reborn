# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The names of graphics cards on Linux from their driver's files (#893), read from memory on every OS."""
import io
import posixpath

import pytest

from sethlans_worker_agent.cards import inventory, linux_names, os_probe_linux
from sethlans_worker_agent.cards.linux_names import AMD, NVIDIA, driver_name, listed_name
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


PCI_LIST = '/usr/share/misc/pci.ids'
PCI = ('# Version: 2026.01.01\n\n'
       '0e11  Compaq Computer Corporation\n\t13c0  Another thing with this number\n'
       '1002  Advanced Micro Devices, Inc. [AMD/ATI]\n'
       '\t13c0  Granite Ridge [Radeon Graphics]\n'
       '\t164e  Raphael\n'
       '\t744c  Navi 31 [Radeon RX 7900 XT/7900 XTX]\n\t\t1da2 e471  A board\n'
       '# a comment in the block\n'
       '10de  NVIDIA Corporation\n\t2c02  GB203 [GeForce RTX 5080]\n\t7777  Only below NVIDIA\n'
       '8086  Intel Corporation\n\t13c0  Not this either\n\t56a0  DG2 [Arc A770]\n\t46d3  Alder Lake-N [Intel Graphics]\n'
       'C 03  Display controller\n\t00  VGA compatible controller\n')


@pytest.mark.parametrize('maker, vendor, device, name', [
    ('AMD', AMD, 0x13C0, 'AMD Radeon Graphics (Granite Ridge)'),
    ('AMD', AMD, 0x164E, 'AMD Raphael'),
    ('AMD', AMD, 0x7777, ''),
    ('NVIDIA', NVIDIA, 0x2C02, 'NVIDIA GeForce RTX 5080 (GB203)'),
    ('Intel', 0x8086, 0x56A0, 'Intel Arc A770 (DG2)'),
    ('Intel', 0x8086, 0x46D3, 'Intel Graphics (Alder Lake-N)'),
], ids=['built-in', 'no-brackets', 'only-below-another-vendor', 'nvidia', 'intel', 'maker-in-the-entry'])
def test_the_pci_list_by_vendor_and_device(files, maker, vendor, device, name):
    """#904: only the vendor's own block counts, and the file is read once."""
    files[PCI_LIST] = PCI
    assert [listed_name(maker, vendor, device) for _ in range(2)] == [name] * 2
    assert files.opened.count(PCI_LIST) == 1


@pytest.mark.parametrize('text', [None, '', '\x00\n\t\n1002\n\t13c0\n', '#' * linux_names.PCI_CAP + '\n' + PCI],
                         ids=['missing', 'empty', 'odd', 'too-large'])
def test_an_unusable_pci_list_leaves_it_to_the_other_place(files, text):
    """#904: no name and no error."""
    if text is not None:
        files[PCI_LIST] = text
    assert listed_name('AMD', AMD, 0x13C0) == ''
    files['/usr/share/hwdata/pci.ids'] = PCI
    assert listed_name('AMD', AMD, 0x13C0) == 'AMD Radeon Graphics (Granite Ridge)'


@pytest.mark.parametrize('device, revision, name, stand_in, asked', [
    (0x13C0, 0xE5, 'AMD Radeon Graphics (Granite Ridge)', True, True),
    (0x744C, 0xCC, 'AMD Radeon RX 7900 XT', False, False),
    (0x9999, 0x01, 'AMD GPU 1002:9999', True, True),
], ids=['built-in', 'driver-knows', 'nobody-knows'])
def test_the_probe_asks_the_pci_list_last(files, monkeypatch, device, revision, name, stand_in, asked):
    """#904: and the name stays a stand-in, so Blender's is taken where it has one."""
    files.update({AMD_IDS: IDS, PCI_LIST: PCI})
    sysfs = {'class': '0x030000', 'vendor': '0x1002', 'device': hex(device), 'revision': hex(revision)}
    monkeypatch.setattr(os_probe_linux, 'read_text', lambda path: sysfs.get(posixpath.basename(path.replace('\\', '/'))))
    monkeypatch.setattr(os_probe_linux.os.path, 'realpath', lambda path: path)
    card = os_probe_linux._card('/sys/devices/0000:0f:00.0', '/sys/devices/', '/')
    assert (card.name, card.stand_in_name, PCI_LIST in files.opened) == (name, stand_in, asked)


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

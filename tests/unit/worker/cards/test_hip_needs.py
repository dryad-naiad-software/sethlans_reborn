# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""On Linux the note of an AMD card Blender does not offer says what Blender needs and what is missing (#827)."""
import pytest

from sethlans_worker_agent.cards import hip_needs, inventory
from sethlans_worker_agent.cards.payload import MAX_TEXT, text
from tests.unit.worker.cards._card_ids import (
    KEY_5090, KEY_XT_03, KEY_XT_23, RTX_5090_OPTIX, RX_7900_XT_03, blender, os_card,
)

AMD = os_card(KEY_XT_03, 'AMD Radeon', 0x1002, 0x744C)
AMD_2 = os_card(KEY_XT_23, 'AMD Radeon', 0x1002, 0x744C)
NVIDIA = os_card(KEY_5090, 'NVIDIA GeForce', 0x10DE, 0x2B85)
PLAIN = 'not offered by Blender 4.5.8'


def _cache(root, *names):
    (root / 'etc').mkdir()
    (root / 'etc' / 'ld.so.cache').write_bytes(b'\0'.join([b'glibc-ld.so.cache1.1', *names, b'']))


def _rocm(root, name):
    (root / 'opt' / 'rocm' / 'lib').mkdir(parents=True)
    (root / 'opt' / 'rocm' / 'lib' / name).write_bytes(b'')


class TestLibrary:
    """#827: looked for where Blender's loader looks, without loading it."""

    def test_not_there(self, tmp_path):
        _cache(tmp_path, b'libc.so.6', b'/usr/lib/libc.so.6')

        assert hip_needs.library_found(root=str(tmp_path)) is False

    @pytest.mark.parametrize('version', [b'6', b'7'])
    def test_known_to_the_loader(self, tmp_path, version):
        _cache(tmp_path, b'libamdhip64.so.' + version, b'/somewhere/libamdhip64.so.' + version)

        assert hip_needs.library_found(root=str(tmp_path)) is True

    def test_in_the_rocm_folder(self, tmp_path):
        _rocm(tmp_path, 'libamdhip64.so.7')

        assert hip_needs.library_found(root=str(tmp_path)) is True

    def test_another_version_or_no_cache_is_not_certain(self, tmp_path):
        assert hip_needs.library_found(root=str(tmp_path)) is None  # no loader cache to read
        _cache(tmp_path, b'libamdhip64.so.5')
        assert hip_needs.library_found(root=str(tmp_path)) is None


class TestKfd:

    @pytest.mark.parametrize('exists, allowed, expected', [
        (False, False, 'missing'), (True, False, 'refused'), (True, True, 'works')])
    def test_state(self, mocker, exists, allowed, expected):
        """#827: missing, not readable and writable by this user, or fine."""
        mocker.patch.object(hip_needs.os.path, 'exists', return_value=exists)
        access = mocker.patch.object(hip_needs.os, 'access', return_value=allowed)

        assert expected in hip_needs._kfd_text(hip_needs.KFD)
        if exists:
            access.assert_called_once_with(hip_needs.KFD, hip_needs.os.R_OK | hip_needs.os.W_OK)


class TestNote:

    @pytest.fixture(autouse=True)
    def _machine(self, mocker):
        self.library = mocker.patch.object(hip_needs, 'library_found', return_value=False)
        self.kfd = mocker.patch.object(hip_needs, '_kfd_text', return_value='refused here')

    @staticmethod
    def _note(os_cards, blender_cards, platform_name='linux'):
        return inventory.build(os_cards, blender_cards, '4.5.8', platform_name=platform_name).cards[0].note

    def test_names_both_needs_and_what_is_missing(self):
        """#827: Blender says nothing about either."""
        note = self._note((AMD,), [])

        assert note.startswith(PLAIN)
        for part in ('HIP library', 'not found here', '/dev/kfd', 'render and video', 'refused here'):
            assert part in note

    @pytest.mark.parametrize('library', [True, False, None])
    def test_fits_the_report_to_the_manager(self, library):
        """#827: the manager keeps 200 printable ASCII characters of a note."""
        self.library.return_value = library
        self.kfd.return_value = 'the device is missing here'  # the longest text
        note = inventory.build((AMD,), [], '10.10.10', platform_name='linux').cards[0].note

        assert text(note, MAX_TEXT) == note

    @pytest.mark.parametrize('os_cards, blender_cards, platform_name', [
        ((AMD,), [], 'win32'),
        ((NVIDIA,), [], 'linux'),
        ((AMD_2, AMD), [blender(RX_7900_XT_03, 'HIP', 'x')], 'linux'),  # HIP works: another reason
    ], ids=['windows', 'nvidia', 'another-amd-card-works'])
    def test_other_notes_are_unchanged(self, os_cards, blender_cards, platform_name):
        """#827: only an AMD card on Linux, and only while HIP may be what is missing."""
        assert self._note(os_cards, blender_cards, platform_name) == PLAIN
        self.library.assert_not_called()

    def test_an_nvidia_card_that_works_says_nothing_about_hip(self):
        """#827: the AMD card beside it still gets its note."""
        cards = inventory.build((NVIDIA, AMD), [blender(RTX_5090_OPTIX, 'OPTIX', 'x')], '4.5.8',
                                platform_name='linux').cards

        assert cards[0].note == '' and '/dev/kfd' in cards[1].note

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


class TestLibrary:
    """#827: looked for where Blender's loader looks, under the names this Blender asks for, without loading it."""

    @pytest.mark.parametrize('version, names', [
        ('4.2.8', ('.5', '')), ('4.2.9', ('.5',)), ('4.3.2', ('.5', '')), ('4.4.0', ('.6',)), ('4.5.2', ('.6',)),
        ('4.5.3', ('.6', '.7')), ('5.0.0', ('.6', '.7', '')), ('4.1.1', ()), (None, ()),
    ])
    def test_names_by_blender_version(self, version, names):
        assert hip_needs.library_names(version) == tuple('libamdhip64.so' + name for name in names)

    @pytest.mark.parametrize('name, blender_version, expected', [
        (b'libamdhip64.so.7', '4.5.8', True), (b'libamdhip64.so.7', '4.5.2', False),
        (b'libamdhip64.so.6', '4.5.2', True), (b'libamdhip64.so', '4.5.8', False), (b'libamdhip64.so', '5.0.0', True),
        (b'libc.so.6', '4.5.8', False), (b'libamdhip64.so.6', None, None),
    ])
    def test_known_to_the_loader(self, tmp_path, name, blender_version, expected):
        _cache(tmp_path, name, b'/somewhere/' + name)

        assert hip_needs.library_found(blender_version, root=str(tmp_path)) is expected

    @pytest.mark.parametrize('folder', ['opt/rocm/lib', 'opt/rocm/hip/lib'])
    def test_in_a_rocm_folder(self, tmp_path, folder):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / 'libamdhip64.so.7').write_bytes(b'')

        assert hip_needs.library_found('4.5.8', root=str(tmp_path)) is True

    def test_no_loader_cache_is_not_certain(self, tmp_path):
        assert hip_needs.library_found('4.5.8', root=str(tmp_path)) is None


class TestKfd:

    @pytest.mark.parametrize('exists, allowed, expected', [
        (False, False, None), (True, False, False), (True, True, True)])
    def test_state(self, mocker, exists, allowed, expected):
        """#827: missing, not readable and writable by this user, or fine."""
        mocker.patch.object(hip_needs.os.path, 'exists', return_value=exists)
        access = mocker.patch.object(hip_needs.os, 'access', return_value=allowed)

        assert hip_needs._kfd_works(hip_needs.KFD) is expected
        if exists:
            access.assert_called_once_with(hip_needs.KFD, hip_needs.os.R_OK | hip_needs.os.W_OK)


class TestNote:

    @pytest.fixture(autouse=True)
    def _machine(self, mocker):
        self.library = mocker.patch.object(hip_needs, 'library_found', return_value=False)
        self.kfd = mocker.patch.object(hip_needs, '_kfd_works', return_value=False)

    @staticmethod
    def _note(os_cards, blender_cards, platform_name='linux'):
        return inventory.build(os_cards, blender_cards, '4.5.8', platform_name=platform_name).cards[0].note

    def test_names_both_needs_and_what_is_missing(self):
        """#827: Blender says nothing about either."""
        note = self._note((AMD,), [])

        assert note.startswith(PLAIN)
        for part in ('HIP library', 'not found here', '/dev/kfd', 'render and video', 'refused here'):
            assert part in note

    def test_says_so_when_both_are_there(self):
        """#827: then neither is the reason."""
        self.library.return_value = self.kfd.return_value = True

        note = self._note((AMD,), [])

        assert note.startswith(PLAIN) and 'are met here' in note and 'missing' not in note

    @pytest.mark.parametrize('library', [True, False, None])
    @pytest.mark.parametrize('kfd', [True, False, None])
    def test_fits_the_report_to_the_manager(self, library, kfd):
        """#827: the manager keeps 200 printable ASCII characters of a note."""
        self.library.return_value, self.kfd.return_value = library, kfd
        note = inventory.build((AMD,), [], '10.10.10', platform_name='linux').cards[0].note

        assert text(note, MAX_TEXT) == note

    @pytest.mark.parametrize('os_cards, blender_cards, platform_name', [
        ((AMD,), [], 'win32'),
        ((NVIDIA,), [], 'linux'),
        ((AMD_2, AMD), [blender(RX_7900_XT_03, 'HIP', 'x')], 'linux'),  # HIP works: another reason
        ((AMD, NVIDIA), [blender(RTX_5090_OPTIX, 'OPTIX', 'x')], 'linux'),  # graphics in the processor
    ], ids=['windows', 'nvidia', 'another-amd-card-works', 'an-nvidia-card-works'])
    def test_other_notes_are_unchanged(self, os_cards, blender_cards, platform_name):
        """#827: only an AMD card on Linux, and only while no AMD or NVIDIA card works."""
        assert self._note(os_cards, blender_cards, platform_name) == PLAIN
        self.library.assert_not_called()

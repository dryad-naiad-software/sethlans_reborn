# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Graphics memory per process on AMD cards from ``/proc/<pid>/fdinfo`` (UL-MEM-1, UL-MEM-2; #752)."""
import logging
import os
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.gpu_memory import amd_fdinfo
from tests.unit.worker.gpu_memory._fdinfo_fixtures import (CARD_B, KEY_A, KEY_B, PLAIN_FILE, amdgpu, amdgpu_older,
                                                           amdgpu_oldest, amdgpu_twice, make_proc)

MIB = 1024 * 1024
UNKNOWN = ({}, {})


def attribute(root, pids, keys=(KEY_A, KEY_B)):
    return amd_fdinfo.attribute(keys, frozenset(pids), str(root))


@pytest.fixture(autouse=True)
def _forget_warnings():
    amd_fdinfo.reset_for_tests()
    yield
    amd_fdinfo.reset_for_tests()


class TestParse:

    @pytest.mark.parametrize('text', [amdgpu(), amdgpu_older(), amdgpu_twice()],
                             ids=['resident names', 'older names', 'kernel 6.6'])
    def test_an_open_device(self, text):
        """UL-MEM-1, UL-MEM-2: every name set gives card, client (6.6: the first of two) and both sizes."""
        assert amd_fdinfo.parse_descriptor(text) == (KEY_A, '41', 1024 * MIB, 64 * MIB)

    @pytest.mark.parametrize('size, expected', [
        ('0', 0), ('4097', 4097), ('3 KiB', 3072), ('2 MiB', 2 * MIB),   # the kernel picks the shortest unit
        ('2 GiB', None), ('-1 KiB', None), ('', None), ('lots', None), ('9' * 21, None)])
    def test_the_unit_is_read_and_rubbish_is_unknown(self, size, expected):
        """UL-MEM-1: no unit is bytes; what is not a size is unknown, not 0."""
        found = amd_fdinfo.parse_descriptor(amdgpu(vram=size, gtt=size))
        assert (found.vram, found.overflow) == (expected, expected)

    def test_a_missing_overflow_name_is_unknown_and_leaves_the_card_figure(self):
        """UL-MEM-2: a kernel that does not name the memory outside the card gives no 0."""
        found = amd_fdinfo.parse_descriptor(amdgpu(gtt=None))
        assert found.vram == 1024 * MIB and found.overflow is None

    def test_a_name_given_twice_is_not_trusted(self):
        """UL-MEM-1: two different sizes under one name are no figure."""
        assert amd_fdinfo.parse_descriptor(amdgpu() + "drm-resident-vram:\t1 KiB\n").vram is None

    @pytest.mark.parametrize('again', [f'drm-pdev:\t{CARD_B}\n', 'drm-driver:\tother\n'])
    def test_two_different_cards_or_drivers_are_no_card(self, again):
        """UL-MEM-1: only the client id may come twice with two values."""
        found = amd_fdinfo.parse_descriptor(amdgpu_twice() + again)
        assert found.key == (None if 'pdev' in again else KEY_A)
        assert amd_fdinfo.parse_descriptor(amdgpu_twice() + again + amdgpu_twice()) == found  # never trusted again

    @pytest.mark.parametrize('text', [PLAIN_FILE, '', amdgpu(driver='i915'), amdgpu(driver='nvidia-drm')],
                             ids=['a file', 'empty', 'intel', 'nvidia'])
    def test_other_files_and_drivers_are_nothing(self, text):
        assert amd_fdinfo.parse_descriptor(text) is None

    def test_the_names_before_the_common_ones_are_seen_but_unknown(self):
        """UL-MEM-1: on such a kernel a render must not read as "holds 0"."""
        assert amd_fdinfo.parse_descriptor(amdgpu_oldest()) == (KEY_A, None, None, None)


class TestAttribute:

    def test_per_card_and_pid(self, tmp_path):
        """UL-MEM-1: two cards, several devices of one process summed, only the given pids read."""
        root = make_proc(tmp_path / 'proc', {
            4100: [PLAIN_FILE, amdgpu(client=1, vram='600 MiB', gtt='1 MiB'),
                   amdgpu(client=2, vram='1536 KiB', gtt='512 KiB'), amdgpu(CARD_B, 3, '4 MiB', '0')],
            4200: [amdgpu(client=4, vram='512 KiB', gtt='7 MiB')], 9999: [amdgpu(client=5, vram='8000 MiB')]})
        assert attribute(root, {4100, 4200}) == ({KEY_A: {4100: 601, 4200: 0}, KEY_B: {4100: 4}},
                                                 {KEY_A: {4100: 1, 4200: 7}, KEY_B: {4100: 0}})

    def test_a_copied_descriptor_counts_once_per_card(self, tmp_path):
        """UL-MEM-1: the same ``drm-client-id``, in one process and in its child; another card's id is its own."""
        root = make_proc(tmp_path / 'proc', {4100: [amdgpu(client=7), amdgpu(client=7), amdgpu(CARD_B, 7, '5 MiB')],
                                             4200: [amdgpu(client=7)]})
        assert attribute(root, {4200, 4100}).vram == {KEY_A: {4100: 1024}, KEY_B: {4100: 5}}

    def test_a_copied_descriptor_of_kernel_6_6_counts_once(self, tmp_path):
        """UL-MEM-1: with both client ids printed, a copy repeats both and another open device neither."""
        root = make_proc(tmp_path / 'proc', {4100: [amdgpu_twice(client=7), amdgpu_twice(client=7)],
                                             4200: [amdgpu_twice(client=7), amdgpu_twice(client=8, vram_kib=2048)]})
        assert attribute(root, {4100, 4200}).vram == {KEY_A: {4100: 1024, 4200: 2}, KEY_B: {}}

    def test_a_process_without_an_open_device_or_gone_holds_nothing(self, tmp_path):
        """UL-MEM-1: known to use no card, so the cards are attributed."""
        root = make_proc(tmp_path / 'proc', {4100: [PLAIN_FILE], 4200: []})
        assert attribute(root, {4100, 4200, 4300}) == ({KEY_A: {}, KEY_B: {}}, {KEY_A: {}, KEY_B: {}})

    @pytest.mark.parametrize('gone', [FileNotFoundError, ProcessLookupError])
    def test_a_process_that_goes_away_half_way_keeps_what_was_read(self, tmp_path, monkeypatch, gone):
        """UL-MEM-1: the end of a process is no reading fault."""
        root = make_proc(tmp_path / 'proc', {4100: [amdgpu(client=1, vram='9 MiB'), amdgpu(client=2)]})
        real = amd_fdinfo._read
        read = []

        def reading(path):
            read.append(path)
            if len(read) > 1:
                raise gone(path)
            return real(path)

        monkeypatch.setattr(amd_fdinfo.os, 'listdir', lambda path: ['0', '1'])
        monkeypatch.setattr(amd_fdinfo, '_read', reading)
        assert attribute(root, {4100}).vram == {KEY_A: {4100: 9}, KEY_B: {}}

    @pytest.mark.parametrize('error', [PermissionError, OSError])
    @pytest.mark.parametrize('where', ['folder', 'file'])
    def test_a_process_that_may_not_be_read_makes_every_card_unknown(self, tmp_path, monkeypatch, error, where):
        """UL-MEM-1: a sum without that process would be too low, so there is none."""
        root = make_proc(tmp_path / 'proc', {4100: [amdgpu()], 4200: [PLAIN_FILE]})
        name = 'listdir' if where == 'folder' else '_read'
        target = amd_fdinfo.os if where == 'folder' else amd_fdinfo
        real = getattr(target, name)

        def guarded(path):
            if os.path.join(str(root), '4200') in str(path):
                raise error(13, 'refused', str(path))
            return real(path)

        monkeypatch.setattr(target, name, guarded)
        assert attribute(root, {4100, 4200}) == UNKNOWN
        assert attribute(root, {4100}).vram == {KEY_A: {4100: 1024}, KEY_B: {}}

    def test_too_many_open_files_are_unknown_not_cut(self, tmp_path, monkeypatch):
        """UL-MEM-1: the bound on the work never gives a part of the figure."""
        monkeypatch.setattr(amd_fdinfo, 'MAX_DESCRIPTORS', 1)
        root = make_proc(tmp_path / 'proc', {4100: [amdgpu(), PLAIN_FILE]})
        assert attribute(root, {4100}) == UNKNOWN

    @pytest.mark.parametrize('text, vram, overflow', [
        (amdgpu(CARD_B, vram=None), {KEY_A}, {KEY_A, KEY_B}),
        (amdgpu(CARD_B, gtt=None), {KEY_A, KEY_B}, {KEY_A}),
        (amdgpu(CARD_B, client='x'), {KEY_A}, {KEY_A}),
        (amdgpu_oldest(CARD_B), {KEY_A}, {KEY_A}),
        (amdgpu('nowhere'), set(), set())], ids=['no card size', 'no overflow size', 'no client', 'old kernel', 'no card'])
    def test_an_unknown_figure_takes_out_its_card_only(self, tmp_path, text, vram, overflow):
        """UL-MEM-1, UL-MEM-2: also when a good descriptor of that card comes before and after it."""
        good = [amdgpu(CARD_B, client=8), amdgpu(client=6)]
        root = make_proc(tmp_path / 'proc', {4100: good + [text, amdgpu(CARD_B, client=9)]})
        found = attribute(root, {4100})
        assert (set(found.vram), set(found.overflow)) == (vram, overflow)

    def test_a_card_nobody_asked_for_is_left_out(self, tmp_path):
        root = make_proc(tmp_path / 'proc', {4100: [amdgpu(CARD_B)]})
        assert attribute(root, {4100}, keys=(KEY_A,)) == ({KEY_A: {}}, {KEY_A: {}})

    def test_without_a_process_folder_every_card_is_unknown(self, tmp_path):
        """UL-MEM-1: no ``/proc`` is not "every process is gone"."""
        assert attribute(tmp_path / 'none', {4100}) == UNKNOWN


class TestWarning:
    """UL-MEM-1: a process that cannot be read takes every AMD card away, so it is said once, with its name."""

    @pytest.fixture
    def machine(self, tmp_path, monkeypatch):
        """Two processes; those in ``machine.refused`` cannot be listed."""
        root = make_proc(tmp_path / 'proc', {4100: [amdgpu()], 4200: [PLAIN_FILE]})
        (root / '4200' / 'comm').write_bytes(b'render app\n')
        real = os.listdir

        found = SimpleNamespace(refused={4100, 4200}, sample=lambda pids=(4100, 4200): attribute(root, pids))

        def guarded(path):
            if any(os.path.join(str(root), str(pid)) in str(path) for pid in found.refused):
                raise PermissionError(13, 'refused')
            return real(path)

        monkeypatch.setattr(amd_fdinfo.os, 'listdir', guarded)
        return found

    def test_one_per_process_with_its_name_and_error(self, machine, caplog):
        with caplog.at_level(logging.WARNING, logger=amd_fdinfo.logger.name):
            for _ in range(3):
                assert machine.sample() == UNKNOWN
        assert [record.levelname for record in caplog.records] == ['WARNING', 'WARNING']
        first, second = (record.getMessage() for record in caplog.records)
        assert 'process 4100 (name unknown)' in first and "process 4200 ('render app')" in second
        assert 'refused' in first and 'refused' in second

    def test_again_only_after_it_was_read_or_its_number_was_free(self, machine, caplog):
        with caplog.at_level(logging.WARNING, logger=amd_fdinfo.logger.name):
            machine.refused = {4200}
            machine.sample()
            machine.refused = set()
            assert machine.sample().vram == {KEY_A: {4100: 1024}, KEY_B: {}}
            machine.refused = {4200}
            machine.sample()
            assert len(caplog.records) == 2
            machine.sample((4100,))
            machine.sample()
        assert len(caplog.records) == 3


@pytest.mark.skipif(not os.path.isdir('/proc/self/fdinfo'), reason='needs a Linux process folder')
def test_the_real_process_folder_is_readable():
    """UL-MEM-1: this process has no graphics device of that card open, so it is known to hold nothing."""
    assert amd_fdinfo.attribute({KEY_A}, frozenset({os.getpid()})) == ({KEY_A: {}}, {KEY_A: {}})

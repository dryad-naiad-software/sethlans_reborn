# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""BM-2: the benchmark identity of a card, shared by the worker and the manager."""
import pytest

from shared.benchmark_identity import device_identity


def test_the_apple_gpu_is_identified_by_its_name():
    """BM-2: ``apple:<name>``, stripped, the name cut to 128."""
    assert device_identity('apple-gpu', None, None, None, '  Apple M2 Pro ') == 'apple:Apple M2 Pro'
    assert len(device_identity('apple-gpu', None, None, None, 'x' * 400)) == len('apple:') + 128


@pytest.mark.parametrize('name', ['', '   ', 'apple-gpu', None])
def test_an_apple_gpu_without_a_real_name_has_no_identity(name):
    """BM-2: an empty name, or the key itself, is no name."""
    assert device_identity('apple-gpu', None, None, None, name) is None


def test_a_pci_card_keeps_its_card_kind_and_never_uses_a_name():
    """BM-2: unchanged for PCI cards; without ids there is no identity, whatever the name."""
    assert device_identity('pci:0000:01:00.0', 0x10DE, 0x2704, 0xA1, 'RTX') == '10de:2704:00a1'
    assert device_identity('pci:0000:01:00.0', None, None, None, 'RTX') is None


def test_the_apple_identity_is_the_same_from_the_workers_and_the_managers_text():
    """BM-2: ``<``, a backtick and a non-ASCII character become ``?`` in both texts; the rule is idempotent."""
    raw = 'Apple <M2>`Proé ' + 'x' * 200
    worker_text = ''.join(ch if ' ' <= ch <= '~' else '?' for ch in raw)[:128]  # the card report's own cleaning
    stored = worker_text.replace('<', '?').replace('>', '?').replace('`', '?')[:128]  # the manager's stored name
    identity = device_identity('apple-gpu', None, None, None, raw)
    assert identity == device_identity('apple-gpu', None, None, None, worker_text)
    assert identity == device_identity('apple-gpu', None, None, None, stored)
    assert identity.startswith('apple:Apple ?M2??Pro?')

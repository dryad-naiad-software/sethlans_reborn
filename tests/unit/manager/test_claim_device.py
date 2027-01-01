# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the manager keeps of the device in a claim, and how it is said (#881)."""

from types import SimpleNamespace

import pytest

from workers.services import claim_device
from workers.services.claim_device import MAX_CARDS, device_of_claim, rendered_on

from .card_report_helpers import card, stored

A, B, UNKNOWN = 'pci:0000:01:00.0', 'pci:0000:02:00.0', 'pci:0000:09:00.0'
GEFORCE, RADEON = 'GeForce RTX 5080', 'Radeon RX 7900 XT'


@pytest.fixture
def warnings(monkeypatch):
    lines = []
    monkeypatch.setattr(claim_device.logger, 'warning', lambda text, *args: lines.append(text % args))
    return lines


def _worker(*cards):
    return SimpleNamespace(name='Bench', card_status=stored(cards=list(cards)))


@pytest.mark.parametrize('device, cards', [
    ({'kind': 'gpu', 'card_keys': [A, B]}, [
        {'key': A, 'card_kind': '10de:2c02:00a1', 'name': GEFORCE, 'twin': False},
        {'key': B, 'card_kind': '1002:744c:none', 'name': RADEON, 'twin': False}]),
    ({'kind': 'gpu', 'card_keys': [UNKNOWN]}, [{'key': UNKNOWN, 'card_kind': None, 'name': None, 'twin': False}]),
    ({'kind': 'gpu', 'card_keys': ['apple-gpu']}, [
        {'key': 'apple-gpu', 'card_kind': None, 'name': 'Apple M4', 'twin': False}]),
    ({'kind': 'cpu', 'card_keys': []}, []),
], ids=['two-makes', 'unknown-card', 'apple', 'processor'])
def test_the_cards_get_the_name_and_model_the_machine_reported(warnings, device, cards):
    """#881: from the stored card report; a card that is not in it is kept as unknown."""
    worker = _worker(card(key=A, name=GEFORCE, vendor_id=0x10de, device_id=0x2c02, revision_id=0xa1),
                     card(key=B, name=RADEON, vendor_id=0x1002, device_id=0x744c, revision_id=None),
                     card(key='apple-gpu', name='Apple M4', vendor_id=None, device_id=None, revision_id=None))
    assert device_of_claim(worker, device, 7) == {'kind': device['kind'], 'cards': cards}
    assert warnings == []


@pytest.mark.parametrize('device', [
    'gpu', [], 7, {}, {'kind': 'gpu'}, {'kind': 'gpu', 'card_keys': []}, {'kind': 'gpu', 'card_keys': A},
    {'kind': 'gpu', 'card_keys': [A, A]}, {'kind': 'gpu', 'card_keys': [A, None]}, {'kind': 'gpu', 'card_keys': [[A]]},
    {'kind': 'gpu', 'card_keys': ['x' * 100_000]}, {'kind': 'gpu', 'card_keys': [A.upper()]},
    {'kind': 'gpu', 'card_keys': [f'pci:0000:{bus:02x}:00.0' for bus in range(MAX_CARDS + 1)]},
    {'kind': 'cpu', 'card_keys': [A]}, {'kind': ['gpu'], 'card_keys': [A]}, {'kind': 'tpu', 'card_keys': [A]},
    {'kind': 'gpu', 'card_keys': [A], 'name': 'mine'},
], ids=range(17))
def test_an_unusable_device_is_not_kept(warnings, device):
    """#881: nothing of it is stored, and one short line is logged."""
    assert device_of_claim(_worker(), device, 7) is None
    assert len(warnings) == 1 and len(warnings[0]) < 350


def _gpu(*names):
    return {'kind': 'gpu', 'cards': [{'key': A, 'card_kind': None, 'name': name} for name in names]}


@pytest.mark.parametrize('job, said', [
    ({'device': _gpu(GEFORCE)}, (GEFORCE, None)),
    ({'device': _gpu(RADEON, RADEON)}, ('2 x Radeon RX 7900 XT', None)),
    ({'device': _gpu(GEFORCE, RADEON)}, ('GeForce RTX 5080 + Radeon RX 7900 XT', None)),
    ({'device': {'kind': 'cpu', 'cards': []}}, ('Processor', None)),
    ({'device': _gpu(GEFORCE, None)}, (None, 'not_known')),
    ({'device': None}, (None, 'not_recorded')),
    ({'device': _gpu(GEFORCE), 'render_engine': 'BLENDER_EEVEE_NEXT'}, (None, 'not_known')),
    ({'device': None, 'render_engine': 'WORKBENCH'}, (None, 'not_known')),
    ({'device': _gpu(GEFORCE), 'renderer': 'UNREAL', 'render_engine': 'WORKBENCH'}, (GEFORCE, None)),
    ({'device': _gpu(GEFORCE), 'status': 'QUEUED'}, (None, None)),
    ({'device': _gpu(GEFORCE), 'status': 'CANCELED', 'started_at': None}, (None, None)),
], ids=['one', 'two-alike', 'two-different', 'processor', 'nameless', 'not-sent', 'eevee', 'workbench', 'unreal',
        'waits-again', 'canceled-while-waiting'])
def test_how_it_is_said(job, said):
    """#881: a job that waits again says nothing of its earlier try."""
    assert rendered_on(**{'status': 'DONE', 'started_at': 1, 'renderer': 'BLENDER', 'render_engine': 'CYCLES',
                          **job}) == said


@pytest.mark.parametrize('keys, said', [
    ([B], 'GeForce RTX 5080 (PCI 02:00.0)'), ([A, B], '2 x GeForce RTX 5080'), ([UNKNOWN], RADEON),
    ([B, UNKNOWN], f'GeForce RTX 5080 (PCI 02:00.0) + {RADEON}'),
], ids=['one-twin', 'both', 'another-card', 'twin-and-another'])
def test_one_of_two_equal_cards_is_said_with_its_address(keys, said):
    """#893: the machine has two of the same name; the name itself is kept plain."""
    worker = _worker(card(key=A, name=GEFORCE), card(key=B, name=GEFORCE), card(key=UNKNOWN, name=RADEON))
    device = device_of_claim(worker, {'kind': 'gpu', 'card_keys': keys}, 7)
    assert all('PCI' not in kept['name'] for kept in device['cards'])
    assert rendered_on('DONE', 1, 'BLENDER', 'CYCLES', device) == (said, None)

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker page's "Benchmarks waiting" section in a real browser (BM-3a).

Chromium drives ``/`` of the real worker WSGI app (``_worker_cards_browser``); ``/api/status``
carries ``benchmark_parked`` from ``benchmark.due.parked_snapshot()``, seeded with ``set_parked``.
"""

import pytest
from playwright.sync_api import expect

from sethlans_worker_agent.benchmark import due

from . import _worker_cards_browser as ui


@pytest.fixture
def worker_ui(page, monkeypatch, mocker, tmp_path):
    due.set_parked([])
    with ui.served_worker_ui(page, monkeypatch, mocker, tmp_path) as served:
        yield served
    due.set_parked([])


def _open(page, base_url):
    errors = ui.watch_page(page)
    page.goto(f'{base_url}/#details')
    expect(page.locator('#w-hostname')).not_to_be_empty()
    return errors


def test_parked_devices_are_listed_with_their_reason(page, worker_ui):
    """BM-3a: each parked device shows its key and reason; page text is escaped, never markup. #341."""
    due.set_parked([{'device_key': 'pci:0000:01:00.0', 'reason': 'no <b>Blender</b> installed'},
                    {'device_key': 'pci:0000:02:00.0', 'reason': 'refused by the manager'}])
    errors = _open(page, worker_ui[0])
    page.wait_for_selector('#bm-parked', state='visible')
    rows = page.locator('#bm-parked-list tbody tr')
    expect(rows).to_have_count(2)
    expect(rows.nth(0).locator('td')).to_have_text(['pci:0000:01:00.0', 'no <b>Blender</b> installed'])
    expect(rows.nth(1).locator('td')).to_have_text(['pci:0000:02:00.0', 'refused by the manager'])
    assert page.locator('#bm-parked-list b').count() == 0
    assert errors == []


def test_no_section_when_nothing_is_parked(page, worker_ui):
    """BM-3a: an empty list shows no section. #341."""
    errors = _open(page, worker_ui[0])
    expect(page.locator('#bm-parked')).to_be_hidden()
    assert page.locator('#bm-parked-list tr').count() == 0
    assert errors == []

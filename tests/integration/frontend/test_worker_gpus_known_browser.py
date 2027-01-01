# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The worker page's GPU list while it is empty (#708), in a real browser over the real worker WSGI app."""

import pytest
from playwright.sync_api import expect

from sethlans_worker_agent import hardware_detection
from sethlans_worker_agent.web_ui import status

from . import _worker_cards_browser as ui


@pytest.fixture
def worker_ui(page, monkeypatch, mocker, tmp_path):
    with ui.served_worker_ui(page, monkeypatch, mocker, tmp_path) as served:
        yield served


def test_no_gpus_is_said_only_after_a_detection(page, worker_ui, monkeypatch, mocker):
    """#708: "No GPUs detected" also stood there while the detection ran or no Blender was installed."""
    # The real lookup, which the fixture replaces; no Blender is installed here, so nothing is detected.
    # Through mocker, as in the fixture: monkeypatch would put the fixture's mock back after the test.
    mocker.patch.object(status, 'get_gpu_device_details', hardware_detection.get_gpu_device_details)
    errors = ui.watch_page(page)
    for cached, text in ((None, 'Not known yet'), ([], 'No GPUs detected')):
        monkeypatch.setattr(hardware_detection, '_gpu_details_cache', cached)
        page.goto(f'{worker_ui[0]}/#details')
        page.reload()  # the second round: the address alone is no new load
        expect(page.locator('#hw-gpus')).to_have_text(text)
    assert errors == []


def test_two_equal_cards_are_told_apart(page, worker_ui, mocker):
    """#893: by their addresses, without the mark Blender adds for a screen."""
    records = [{'id': f'CUDA_x_0000:0{bus}:00', 'type': 'CUDA', 'name': name} for bus, name in (
        (1, 'RTX 5080 (Display)'), (2, 'RTX 5080'), (3, 'RTX 5090'))]
    mocker.patch.object(status, 'get_gpu_device_details', return_value=records)
    errors = ui.watch_page(page)
    page.goto(f'{worker_ui[0]}/#details')
    expect(page.locator('#hw-gpus div')).to_have_text(
        ['RTX 5080 (PCI 01:00.0) (CUDA)', 'RTX 5080 (PCI 02:00.0) (CUDA)', 'RTX 5090 (CUDA)'])
    assert errors == []

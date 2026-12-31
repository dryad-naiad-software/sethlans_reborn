# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker page's notes about Unreal in a real browser (UL-ENG-2, UL-SH-4).

Chromium drives ``/`` of the real worker WSGI app (``_worker_cards_browser``); only what the Unreal
code would say is given.
"""
import re

import pytest
from playwright.sync_api import expect

from sethlans_worker_agent import unreal_bridge

from . import _worker_cards_browser as ui

NOTES = [{'level': 'warn', 'text': 'Unreal is off: <b>no engine</b>.'}, {'level': 'ok', 'text': 'The share was found.'},
         {'level': 'info', 'text': 'Its driver is old.'}]


@pytest.fixture
def worker_ui(page, monkeypatch, mocker, tmp_path):
    with ui.served_worker_ui(page, monkeypatch, mocker, tmp_path) as served:
        yield served


def test_the_notes_are_listed_and_go_away(page, worker_ui, monkeypatch):
    """UL-ENG-2: each with its colour, as plain text; the list is hidden again without notes."""
    monkeypatch.setattr(unreal_bridge, 'page_notes', lambda: NOTES)
    errors = ui.watch_page(page)
    page.goto(f'{worker_ui[0]}/#cards')
    items = page.locator('#unreal-notes li')
    expect(items).to_have_text([note['text'] for note in NOTES])
    expect(items.nth(0)).to_have_class(re.compile('status-warn'))
    expect(items.nth(1)).to_have_class(re.compile('status-ok'))
    expect(items.nth(2)).to_have_class('msg')
    monkeypatch.setattr(unreal_bridge, 'page_notes', lambda: [])
    expect(page.locator('#unreal-notes')).to_be_hidden(timeout=15000)  # the page asks every 5 s
    assert errors == []

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The menu of a narrow window in a real browser (#856): it closes and gives the focus back, and the
keyboard never reaches it while it is closed.

Chromium drives the built Angular app served by the real manager (``_manager_worker_list_browser``).
"""
import pytest
from playwright.sync_api import expect

from . import _manager_worker_list_browser as lb

pytestmark = lb.needs_built_frontend

PHONE = {'width': 390, 'height': 844}
IN_MENU = "document.getElementById('main-menu').contains(document.activeElement)"


@pytest.fixture(scope='module')
def chromium():
    """This module's own Chromium (issue #277)."""
    with lb.own_chromium() as browser:
        yield browser


@pytest.fixture
def ui_page(chromium):
    context = chromium.new_context(viewport=PHONE)
    yield context.new_page()
    context.close()


@pytest.fixture
def manager(monkeypatch, transactional_db, settings, tmp_path):
    monkeypatch.setenv('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')
    with lb.served_manager(settings, tmp_path) as base_url:
        yield base_url


def _open_menu(page):
    """Open the menu by keyboard, wait until it holds the focus; returns its button."""
    button = page.get_by_role('button', name='Menu', exact=True)
    button.press('Enter')
    expect(button).to_have_attribute('aria-expanded', 'true')
    page.wait_for_function(IN_MENU)
    return button


def _tab_stops_in_menu(page, presses=25):
    """How many of the next Tab presses land inside the menu."""
    hits = 0
    for _ in range(presses):
        page.keyboard.press('Tab')
        hits += page.evaluate(IN_MENU)
    return hits


def test_every_way_to_close_the_menu_gives_the_focus_back(manager, ui_page):
    """#856: Esc, a tap beside the menu and choosing a page close it; the focus returns to its button."""
    lb.log_in(ui_page, manager)
    menu = ui_page.locator('#main-menu')
    ways = {
        'Esc': lambda: ui_page.keyboard.press('Escape'),
        'backdrop': lambda: ui_page.mouse.click(20, 400),
        'navigation': lambda: menu.get_by_role('link', name='Plugins').press('Enter'),
    }
    for way, close in ways.items():
        button = _open_menu(ui_page)
        close()
        expect(button, way).to_have_attribute('aria-expanded', 'false')
        expect(menu, way).to_be_hidden()
        expect(button, way).to_be_focused()
    ui_page.wait_for_url(f'{manager}/plugins')
    assert _tab_stops_in_menu(ui_page) == 0


def test_the_page_stays_in_place_after_the_menu_was_open(manager, ui_page):
    """#902: the closed menu stands beside the page; nothing can scroll the page towards it."""
    lb.log_in(ui_page, manager)
    button = _open_menu(ui_page)
    ui_page.keyboard.press('Escape')
    expect(button).to_be_focused()
    left = ui_page.evaluate('''() => {
        const main = document.querySelector('main');
        for (let box = main; box; box = box.parentElement) box.scrollLeft = 500;
        return main.getBoundingClientRect().left;
    }''')
    assert left == 0


def test_a_window_made_narrow_has_no_hidden_menu_in_the_tab_order(manager, ui_page):
    """#856: the menu beside the page goes when the window shrinks; it cannot be reached until it is opened."""
    ui_page.set_viewport_size({'width': 1024, 'height': 768})
    lb.log_in(ui_page, manager)
    assert _tab_stops_in_menu(ui_page) > 0, 'a wide window has the menu in its tab order'

    ui_page.set_viewport_size({'width': 768, 'height': 768})
    button = ui_page.get_by_role('button', name='Menu', exact=True)
    expect(button).to_be_visible()
    expect(ui_page.locator('#main-menu')).to_be_hidden()
    assert _tab_stops_in_menu(ui_page) == 0

    _open_menu(ui_page)
    assert _tab_stops_in_menu(ui_page, presses=25) == 25, 'an open menu keeps the focus'
    ui_page.keyboard.press('Escape')
    expect(button).to_have_attribute('aria-expanded', 'false')  # a frame later; it still slides
    expect(button).to_be_focused()
    assert _tab_stops_in_menu(ui_page) == 0


def test_new_project_from_the_menu_opens_its_page_and_back_returns(manager, ui_page):
    """#871: the menu entry leads to the page of a new project; the menu closes and gives the focus back."""
    lb.log_in(ui_page, manager)
    ui_page.goto(f'{manager}/projects')
    button = _open_menu(ui_page)
    ui_page.locator('#main-menu').get_by_role('link', name='New project').press('Enter')
    expect(ui_page).to_have_url(f'{manager}/projects/new')
    expect(ui_page.get_by_role('heading', level=1)).to_have_text('New project')
    expect(ui_page.locator('#main-menu')).to_be_hidden()
    expect(button).to_be_focused()
    ui_page.go_back()
    expect(ui_page).to_have_url(f'{manager}/projects')

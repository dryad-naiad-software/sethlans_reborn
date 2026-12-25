# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``shared/tray/menu_login.py``: the Start at login item (FR-AL-6)."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6", reason="PySide6 required for the tray")
pytest.importorskip("pytestqt", reason="pytest-qt required for qapp")

from shared.tray import app_phase  # noqa: E402
from shared.tray import ipc  # noqa: E402
from shared.tray import launcher_state as ls  # noqa: E402
from shared.tray import phase as phase_mod  # noqa: E402
from shared.tray.menu_login import LOGIN_LABEL  # noqa: E402
from shared.tray.phase import Phase  # noqa: E402
from shared.tray.poller import ManagerSnapshot  # noqa: E402


def _menu_item(settings_dir, phase):
    ctx = SimpleNamespace(settings_dir=settings_dir, quit_flag=threading.Event(), notify=lambda event: None,
                          current_snapshot=ManagerSnapshot, current_worker_state=lambda: "idle",
                          worker_poller=SimpleNamespace(restart_asked=lambda: None))
    menu = app_phase.build_root_menu(app_phase.build_sections(ctx, phase), phase, settings_dir)
    item = next((a for a in menu.actions() if a.text().startswith(LOGIN_LABEL)), None)
    return menu, item


@pytest.mark.parametrize("state, current", [("RUNNING", True), ("FAILED", False)])
def test_a_click_sends_the_opposite_of_the_launchers_tick(qapp, settings_dir, state, current):
    """FR-AL-6: the item is checked as the launcher says, in RUNNING and FAILED; a click writes a signed
    marker with the opposite (``on`` or ``off``)."""
    menu, item = _menu_item(settings_dir, Phase(state, 8080, mode="worker", start_at_login=current))

    assert item.isCheckable() and item.isChecked() is current and item.isEnabled()
    item.trigger()

    payload = json.loads((settings_dir / ipc.MARKER_LOGIN_START).read_text(encoding="utf-8"))
    assert (payload["action"], payload["target"]) == ("login_start", "off" if current else "on")


def test_with_nothing_to_show_the_item_is_disabled_and_says_why(qapp, settings_dir):
    """FR-AL-6: a null setting (refused, or not applicable here) disables the item; the note is shown."""
    note = "Move Sethlans to Applications to start it at login"
    menu, item = _menu_item(settings_dir, Phase("RUNNING", 8080, mode="worker", start_at_login_note=note))

    assert not item.isEnabled() and not item.isChecked() and note in item.text() and item.toolTip() == note


@pytest.mark.parametrize("state", [ls.SETUP, ls.STARTING, ls.STOPPING])
def test_the_item_is_only_in_running_and_failed(qapp, settings_dir, state):
    """FR-AL-6: the launcher reads the tray's markers in RUNNING and FAILED only, so no other menu has it."""
    assert not phase_mod.offers_login_item(Phase(state, 8080))
    assert _menu_item(settings_dir, Phase(state, 8080))[1] is None


def test_a_note_is_shown_in_the_label_even_when_enabled(qapp, settings_dir):
    """FR-AL-6: a menu hides tooltips, so the launcher's note is in the item's text whenever there is one."""
    menu, item = _menu_item(settings_dir, Phase("RUNNING", 8080, mode="worker", start_at_login=True,
                                                start_at_login_note="turned off in Windows Startup apps"))
    assert item.isEnabled() and "turned off in Windows Startup apps" in item.text()


@pytest.mark.parametrize("state, mode", [("RUNNING", "manager"), ("RUNNING", "worker"), ("RUNNING", "manager_worker"),
                                         ("FAILED", None)])
def test_the_item_is_directly_below_reset_and_above_about(qapp, settings_dir, state, mode):
    """FR-AL-6: in every RUNNING and FAILED menu the item sits between "Reset setup..." and "About Sethlans"."""
    menu, _ = _menu_item(settings_dir, Phase(state, 8080, mode=mode, start_at_login=True))
    texts = [a.text() for a in menu.actions()]
    reset = texts.index("Reset setup...")
    assert texts[reset + 1] == LOGIN_LABEL and texts[reset + 2] == "About Sethlans"

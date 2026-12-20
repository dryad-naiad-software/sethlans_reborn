# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Start at login in the launcher loop (FR-AL-3, FR-AL-6).

* :func:`apply_setting`: make the login entry match ``[launcher] start_at_login`` and keep the
  outcome on the loop context (``ctx.login_result``, ``ctx.login_enabled``). It runs on every
  start of a finished setup, before ``STARTING``.
* :func:`apply_after_setup_only`: the same at the end of a saved ``--setup-only`` run.
* :func:`state_fields`: the two ``launcher_state.json`` fields taken from the context on every
  state write (``setup_state.bind_login_source``).
* :func:`handle_tray_request`: the tray's Start at login click, in ``RUNNING`` and ``FAILED``.
  It is read by the loop (never the poll thread), after the quit check and outside the restart
  handling: write the setting (an ``OSError`` becomes the note), apply it, write the state again.
"""
from __future__ import annotations

import logging
from typing import Optional

from launcher import child_env, login_start, setup_state, tray_ipc
from launcher.login_start import result as res
from shared import settings_file

logger = logging.getLogger(__name__)

NOT_APPLIED = frozenset({res.SKIPPED, res.REFUSED})  # the tray shows no tick for these


def _apply(enabled: bool) -> res.Result:
    """``login_start.apply``, and never a stop: any error is a failed Result and a log warning."""
    try:
        result = login_start.apply(enabled, custom_location=child_env.launched_with_custom_settings())
    except Exception as exc:  # noqa: BLE001 - nothing here may stop the loop or a setup
        result = res.failed(exc)
    if result.status == res.FAILED:
        logger.warning("%s", result.note)
    return result


def _rewrite_state() -> None:
    try:
        setup_state.rewrite_launcher_state()
    except OSError as exc:
        logger.warning("Could not write the launcher state: %s", exc)


def apply_setting(ctx) -> None:
    """Apply the saved setting and keep the result on ``ctx`` (module doc)."""
    ctx.login_enabled = settings_file.start_at_login()
    ctx.login_result = _apply(ctx.login_enabled)


def apply_after_setup_only() -> res.Result:
    """Apply the saved setting at the end of a saved ``--setup-only`` run (FR-AL-3). A failure is a log
    warning only: the caller's exit code does not change."""
    return _apply(settings_file.start_at_login())


def state_fields(ctx) -> dict:
    """``start_at_login`` (``True``, ``False`` or ``None``) and its note, for the launcher state file."""
    result = ctx.login_result
    if result is None:
        return dict(setup_state.NO_LOGIN)
    shown = None if result.status in NOT_APPLIED else ctx.login_enabled
    return {"start_at_login": shown, "start_at_login_note": setup_state.clean_reason(result.note) or None}


def _save(enabled: bool) -> None:
    def mutate(parser) -> bool:
        if not parser.has_section(settings_file.SECTION_LAUNCHER):
            parser.add_section(settings_file.SECTION_LAUNCHER)
        parser.set(settings_file.SECTION_LAUNCHER, "start_at_login", "true" if enabled else "false")
        return True
    settings_file.update_settings(mutate)


def handle_tray_request(ctx) -> Optional[bool]:
    """Carry out a pending tray click; the new setting, or ``None`` when there was none or it was not saved."""
    target = tray_ipc.consume_login_marker(ctx.settings_dir, ctx.secret, ctx.tray_pid, ctx.markers_since)
    if target is None:
        return None
    enabled = target == "on"
    try:
        _save(enabled)
    except OSError as exc:
        logger.warning("Could not save the start at login setting: %s", exc)
        ctx.login_result = res.Result(res.FAILED, f"Could not save the setting: {exc}")
        _rewrite_state()
        return None
    ctx.login_enabled = enabled
    ctx.login_result = _apply(enabled)
    _rewrite_state()
    return enabled

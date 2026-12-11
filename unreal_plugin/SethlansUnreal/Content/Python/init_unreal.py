# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sethlans plugin start-up: starts the glue in an interactive editor only (UP-PL-3)."""
import unreal


def _start():
    try:
        from sethlans_unreal.core.launch import interactive_editor
        if not interactive_editor(unreal.SystemLibrary.get_command_line()):
            return
        from sethlans_unreal.glue.startup import start
        start()
    except Exception as exc:  # never raise into the editor's start-up
        unreal.log_error(f"Sethlans: the plugin did not start: {type(exc).__name__}: {exc}")


_start()

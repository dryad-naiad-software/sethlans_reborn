# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Linux login entry: an XDG autostart ``.desktop`` file (FR-AL-4)."""
from __future__ import annotations

from pathlib import Path
from typing import Mapping

from launcher.login_start import _files
from launcher.login_start import result as res

FILE_NAME = "sethlans.desktop"


def desktop_path(home: Path, env: Mapping[str, str]) -> Path:
    """``${XDG_CONFIG_HOME:-~/.config}/autostart/sethlans.desktop`` (a relative XDG value is ignored)."""
    configured = env.get("XDG_CONFIG_HOME", "")
    base = Path(configured) if configured and Path(configured).is_absolute() else home / ".config"
    return base / "autostart" / FILE_NAME


def _string_escape(text: str) -> str:
    """The desktop entry string-value escape: a backslash is written twice."""
    return text.replace("\\", "\\\\")


def exec_line_value(program: Path) -> str:
    """``"<program>" --no-browser``: quoted; ``"``, backtick, ``$`` and backslash escaped inside the
    quotes, ``%`` doubled, then the string-level backslash escape."""
    arg = str(program).replace("%", "%%")
    for char in ('\\', '"', "`", "$"):
        arg = arg.replace(char, "\\" + char)
    return _string_escape(f'"{arg}"') + " --no-browser"


def desktop_text(program: Path) -> str:
    if any(ord(char) < 32 for char in str(program)):
        raise ValueError("the program path holds a control character")
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        "Name=Sethlans",
        f"TryExec={_string_escape(str(program))}",
        f"Exec={exec_line_value(program)}",
        "X-GNOME-Autostart-enabled=true",
        "",
    ])


def _user_disabled(text: str) -> bool:
    """True when the file says Hidden=true or X-GNOME-Autostart-enabled=false."""
    for line in text.splitlines():
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().lower()
        if (key == "Hidden" and value == "true") or (key == "X-GNOME-Autostart-enabled" and value == "false"):
            return True
    return False


def apply(enabled: bool, program: Path, home: Path, env: Mapping[str, str]) -> res.Result:
    """Make the file match ``enabled``; a file the user turned off is left alone and reported."""
    path = desktop_path(home, env)
    if not enabled:
        return res.removed(str(path)) if _files.remove_file(path) else res.Result(res.UNCHANGED)
    existing = _files.read_bytes(path)
    if existing is not None and _user_disabled(existing.decode("utf-8", "replace")):
        return res.Result(res.UNCHANGED, res.NOTE_TURNED_OFF_USER)
    wanted = desktop_text(program).encode("utf-8")
    if existing == wanted:
        return res.Result(res.UNCHANGED)
    _files.write_atomic(path, wanted)
    return res.Result(res.APPLIED)

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Windows login entry: a value under ``HKCU\\...\\Run`` (FR-AL-4).

The registry is an object with ``read(subkey, name)``, ``write(subkey, name, value)`` and
``delete(subkey, name)``, so tests inject a fake; :class:`WinregRegistry` is the real one
(HKCU only). The ``StartupApproved`` key, where Windows records "turned off in Startup
apps", is only ever read.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Union

from launcher.login_start import result as res

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
VALUE_NAME = "Sethlans"


class WinregRegistry:
    """HKCU through :mod:`winreg` (imported on use, so the module loads on any OS)."""

    def read(self, subkey: str, name: str) -> Optional[Union[str, bytes]]:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as key:
                return winreg.QueryValueEx(key, name)[0]
        except FileNotFoundError:
            return None

    def write(self, subkey: str, name: str, value: str) -> None:
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)

    def delete(self, subkey: str, name: str) -> bool:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, name)
        except FileNotFoundError:
            return False
        return True


def run_value(program: Path) -> str:
    """The ``Run`` value: the quoted program and ``--no-browser``."""
    return f'"{program}" --no-browser'


def _turned_off(registry) -> bool:
    """True when Windows marks our entry disabled (an odd first byte: 03 is off, 02/06 are on)."""
    state = registry.read(APPROVED_KEY, VALUE_NAME)
    return isinstance(state, (bytes, bytearray)) and len(state) > 0 and bool(state[0] & 1)


def apply(enabled: bool, program: Path, registry) -> res.Result:
    """Make the ``Run`` value match ``enabled``."""
    if not enabled:
        if registry.delete(RUN_KEY, VALUE_NAME):
            return res.removed("\\".join(("HKEY_CURRENT_USER", RUN_KEY, VALUE_NAME)))
        return res.Result(res.UNCHANGED)
    wanted = run_value(program)
    status = res.UNCHANGED
    if registry.read(RUN_KEY, VALUE_NAME) != wanted:
        registry.write(RUN_KEY, VALUE_NAME, wanted)
        status = res.APPLIED
    return res.Result(status, res.NOTE_TURNED_OFF_WINDOWS if _turned_off(registry) else "")

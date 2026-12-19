# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The scratch folders, environment and answers file of ``tools/install_smoke.py``.

The launcher is given no ``SETHLANS_SETTINGS_DIR``: its per-user folders
(``LOCALAPPDATA``, ``HOME``, ``USERPROFILE``) point into the scratch
folder, so it finds its settings folder the way an installed Sethlans
does (``shared.settings_file.get_settings_dir``), and the answers file
names that same folder as the data folder, as the setup form pre-fills
it. A real install's folders must pass the owner-only and data-folder
checks; this is where the smoke proves it.

Every port the launcher's children bind is a free one picked here and
handed over the way the product reads it, so a Sethlans already running
on the machine is never in the way.
"""

from __future__ import annotations

import os
import pathlib
from typing import Mapping

from _setup_smoke_checks import ADMIN_EMAIL, ADMIN_USERNAME
from _setup_smoke_proc import child_env, free_ports, scratch_folders

from shared import owner_only_acl

MODE = "manager_worker"
# The loopback ports behind the two Caddies and the worker page's LAN port.
PORT_ENV = (
    "SETHLANS_MANAGER_WAITRESS_PORT_PUBLIC",
    "SETHLANS_MANAGER_WAITRESS_PORT_INTERNAL",
    "SETHLANS_MANAGER_CADDY_LOOPBACK_PORT",
    "SETHLANS_WORKER_CADDY_LOOPBACK_PORT",
    "SETHLANS_WORKER_WAITRESS_UPSTREAM_PORT",
    "SETHLANS_WORKER_UI_PORT",
)
WORKER_UI_PORT_ENV = "SETHLANS_WORKER_UI_PORT"
# The manager's documented opt-out of its background Blender fetches, so a
# build does not download Blender releases for a worker that never renders.
NO_FETCH = {"SETHLANS_DISABLE_RELEASE_FETCH": "1"}


def settings_folder(root: pathlib.Path, platform: str) -> pathlib.Path:
    """Where the launcher's settings folder lands with the per-user folders under ``root``.

    The installed default (``shared.settings_file.get_settings_dir`` with no
    ``SETHLANS_SETTINGS_DIR``): ``%LOCALAPPDATA%\\Sethlans``,
    ``~/Library/Application Support/Sethlans``, ``~/.local/share/sethlans``
    (``XDG_DATA_HOME`` is removed from the children's environment).
    """
    folders = scratch_folders(root)
    if platform == "win32":
        return folders["localappdata"] / "Sethlans"
    if platform == "darwin":
        return folders["home"] / "Library" / "Application Support" / "Sethlans"
    return folders["home"] / ".local" / "share" / "sethlans"


def make_scratch(root: pathlib.Path) -> None:
    """The per-user and temp folders under ``root``, owned by this user, as a profile's are."""
    for folder in scratch_folders(root).values():
        if not owner_only_acl.create_owner_only_dir(folder):
            raise FileExistsError(f"{folder} already existed; the scratch folder must be new")


def pick_ports(manager_port: int) -> tuple[int, dict[str, int]]:
    """``(manager port, {port env var: port})``, all distinct; ``manager_port`` 0 picks a free one."""
    picked = free_ports(len(PORT_ENV) + 3)
    if manager_port:
        picked = [port for port in picked if port != manager_port]
    else:
        manager_port = picked.pop()
    return manager_port, dict(zip(PORT_ENV, picked))


def launcher_env(base: Mapping[str, str], root: pathlib.Path, ports: Mapping[str, int]) -> dict:
    """The launcher's environment: ``_setup_smoke_proc.child_env`` (no ``SETHLANS_*`` of ours,
    per-user and temp folders under ``root``), no settings folder, the ports."""
    env = child_env(base, root, None, {"public": ports["SETHLANS_MANAGER_WAITRESS_PORT_PUBLIC"],
                                       "internal": ports["SETHLANS_MANAGER_WAITRESS_PORT_INTERNAL"],
                                       "setup": 0})
    del env["SETHLANS_SETUP_PORT"]  # setup mode's port; unattended setup serves no page
    env.update({name: str(port) for name, port in ports.items()})
    env.update(NO_FETCH)
    env["SETHLANS_LOGIN_START"] = "skip"  # FR-AL-3: the smoke must not write a login entry
    return env


def answers_text(data_dir: pathlib.Path, port: int, password_hash: str, ui_password_file: pathlib.Path) -> str:
    """The answers file (8b schema, ``setup_mode.answers_map.MAPPING``): ``manager_worker`` on
    SQLite, loopback bind, the admin by hash, a CPU worker with no card, the worker page
    password from an owner-only ``*_file`` (FR-UA-1, -2, -3, -7)."""
    return (
        f"[setup]\nmode = {MODE}\n\n"
        f"[paths]\ndata_dir = {data_dir}\n\n"
        f"[server]\nhost = 127.0.0.1\nport = {port}\n\n"
        "[database]\nengine = sqlite\n\n"
        f"[admin]\nusername = {ADMIN_USERNAME}\nemail = {ADMIN_EMAIL}\npassword_hash = {password_hash}\n\n"
        "[worker]\ncompute = cpu\ncards = none\ncombine = false\nunreal_enabled = false\n"
        f"ui_password_file = {ui_password_file}\n"
    )


def launcher_cmd(launcher_dir: pathlib.Path, platform: str) -> list[str]:
    """The launcher in ``launcher_dir``: ``run_launcher`` (PyInstaller output, Windows, Linux),
    else ``sethlans`` (``Sethlans.app/Contents/MacOS``, renamed by ``build_dmg.sh``)."""
    suffix = ".exe" if platform == "win32" else ""
    for name in ("run_launcher", "sethlans"):
        exe = launcher_dir / f"{name}{suffix}"
        if exe.is_file():
            return [os.fspath(exe)]
    raise FileNotFoundError(f"no run_launcher{suffix} or sethlans{suffix} in {launcher_dir}")

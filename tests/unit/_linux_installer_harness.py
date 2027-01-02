# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Runs ``packaging/linux/install.sh`` and ``uninstall.sh`` under bash with fake
system tools, without root and without touching system folders (FR-IN-3, FR-IN-5).

Both scripts only call ``main`` when run directly, so a driver sources the
script, points its system paths (symlink, desktop entry, icons, ``/proc``,
the result folder base) into the scratch folder and calls ``main``.
``install.sh``'s ``install_files`` is replaced by a function that records
``INSTALL``, unless ``real_files=True``; ``uninstall.sh`` runs from a scratch
install folder, so it removes only that.

Fakes, first on ``PATH``, log one line each to the events file (fields split
by ``\\x1f``):

* ``id``: ``id -u`` is 0 (root); ``id -u <name>`` comes from ``USERS``.
* ``runuser``: ``-u <user> -- <command...>`` runs the command;
  ``-l <user> -c <string>`` runs the string with ``bash -c``, so the
  script's quoting is used for real.
* ``readlink -- <dir>/exe`` on a plain file prints the file (the fake
  ``/proc``); anything else goes to the real ``readlink``. ``sleep`` does
  nothing, and the driver's ``kill`` function logs and removes the fake
  ``/proc`` entry instead of signalling anything.
* ``stat -c '%u %a' -- <path>``: root and 755, unless ``STAT_TABLE``
  (see :func:`stat_table`) names the path, so the scratch folders pass the
  root-owned folder rule unless a test says otherwise.
* the launcher (``bin/launcher/run_launcher``): logs its arguments and the
  two ``SETHLANS_SETTINGS_*`` values, writes ``STUB_RESULT`` to the result
  file it is given and exits ``STUB_CODE``.

The stub results are built by the launcher's own result builders. On
Windows the shell is Git Bash's own bash (never WSL's), as in
``tests/unit/tools/_clean_runner.py``; without GNU coreutils (macOS) the
tests skip, since the scripts are Linux-only.
"""
from __future__ import annotations

import functools
import io
import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

import pytest

from launcher.remove_data import _payload
from launcher.unattended_child import failed_result, parsed
from sethlans_manager.setup_mode.result_line import emit
from shared.data_removal import Removal
from tests.unit.tools._clean_runner import IS_WINDOWS, bash_path, git_bash, write_tool

REPO_ROOT = Path(__file__).resolve().parents[2]
LINUX_DIR = REPO_ROOT / "packaging" / "linux"
INSTALL_SH = LINUX_DIR / "install.sh"
UNINSTALL_SH = LINUX_DIR / "uninstall.sh"
COMMON_SH = LINUX_DIR / "common.sh"
MARKER = ".sethlans-install"
LAUNCHER = Path("bin", "launcher", "run_launcher")

SEP = "\x1f"
USERS = "root:0 toor:0 alice:1000"

_LOG = 'printf "%s\\037" {name} "$@" >> "$EVENTS"; printf "\\n" >> "$EVENTS"\n'
_FAKES = {
    "id": '#!/bin/sh\nif [ "$#" -eq 1 ]; then echo 0; exit 0; fi\n'
          'for entry in $USERS; do [ "${entry%%:*}" = "$2" ] && { echo "${entry#*:}"; exit 0; }; done\n'
          'exit 1\n',
    "runuser": '#!/bin/sh\n' + _LOG.format(name="runuser") +
               'case "$1" in\n'
               '  -u) shift 2; [ "$1" = "--" ] && shift; exec "$@" ;;\n'
               '  -l) exec bash -c "$4" ;;\n'
               'esac\nexit 99\n',
    "readlink": '#!/bin/sh\n'
                'if [ "$1" = "--" ] && [ -f "$2" ] && [ ! -L "$2" ]; then\n'
                '  case "$2" in */exe) cat "$2"; exit 0 ;; esac\n'
                'fi\n'
                'for real in /usr/bin/readlink /bin/readlink; do [ -x "$real" ] && exec "$real" "$@"; done\n'
                'exit 1\n',
    "sleep": '#!/bin/sh\nexit 0\n',
    # stat -c '%U' -- <path>: alice (the account of a fake process).
    # stat -c '%u %a' -- <path>: "<uid> <mode>" from STAT_TABLE ("<path>|<uid> <mode>" lines), else root 755.
    "stat": '#!/bin/sh\n[ "$2" = "%U" ] && { echo alice; exit 0; }\nset -f\nIFS="\n"\n'
            'for entry in $STAT_TABLE; do case "$entry" in "$4|"*) echo "${entry#*|}"; exit 0 ;; esac; done\n'
            'echo "0 755"\n',
}
_COREUTILS_PROBE = ('realpath -m -- /x/y >/dev/null && d="$(mktemp -d -p "$1" t.XXXXXX)" && rmdir -- "$d" '
                    '&& stat -c "%u %a" -- / >/dev/null')
FAKE_LAUNCHER = (
    '#!/bin/sh\n' + _LOG.format(name="launcher") +
    'echo "settings:${SETHLANS_SETTINGS_DIR-unset}:${SETHLANS_SETTINGS_FILE-unset}" >> "$EVENTS"\n'
    'out=""; prev=""\n'
    'for arg in "$@"; do\n'
    '  case "$prev" in --setup-result|--remove-data-result) out="$arg" ;; esac\n'
    '  prev="$arg"\n'
    'done\n'
    'if [ -n "$out" ] && [ -n "${STUB_RESULT+set}" ]; then printf "%s\\n" "$STUB_RESULT" > "$out"; fi\n'
    'exit "${STUB_CODE:-0}"\n'
)
_SCRATCH_PATHS = ('SYMLINK_PATH="$SCRATCH/symlink"; DESKTOP_DIR="$SCRATCH/apps"; '
                  'DESKTOP_FILE="$SCRATCH/apps/sethlans.desktop"; ICON_THEME_DIR="$SCRATCH/icons"; '
                  'ICON_DIR="$SCRATCH/icons/apps"; ICON_FILE="$SCRATCH/icons/apps/sethlans.png"; '
                  'LOOKUP_SECONDS="${TEST_LOOKUP_SECONDS:-$LOOKUP_SECONDS}"; '
                  'PROC_DIR="$SCRATCH/proc"; RESULT_BASE="$SCRATCH/tmp"; '
                  'kill() { printf "kill\\037%s\\n" "$*" >> "$EVENTS"; local p; '
                  'for p in "$@"; do rm -rf "${PROC_DIR:?}/$p"; done; }; ')
_STUB_FILES = 'install_files() { echo INSTALL >> "$EVENTS"; }; '


def saved_result() -> str:
    """The result a saved unattended setup leaves, as the launcher builds it."""
    line = io.StringIO()
    emit(line, True, "worker")
    return json.dumps(parsed(line.getvalue().encode(), 0).result)


def invalid_result(error: str) -> str:
    line = io.StringIO()
    emit(line, False, None, [error])
    return json.dumps(parsed(line.getvalue().encode(), 1).result)


def failed_setup_result(error: str) -> str:
    return json.dumps(failed_result(error))


def stat_table(owners: Dict[str, str]) -> str:
    """``STAT_TABLE`` for the fake stat: canonical path -> ``"<uid> <octal mode>"``."""
    return "\n".join(f"{path}|{owner}" for path, owner in owners.items())


def removal_result(code: int, removed=(), left=()) -> str:
    return json.dumps(_payload(code, Removal([Path(p) for p in removed], [(Path(p), why) for p, why in left]))[1])


@dataclass
class Run:
    code: int
    stdout: str
    stderr: str
    events: List[List[str]]

    def calls(self, program: str) -> List[List[str]]:
        return [event[1:] for event in self.events if event[0] == program]

    def order(self) -> List[str]:
        return [event[0] for event in self.events]


@functools.cache
def _has_gnu_coreutils(exe: str) -> bool:
    """Once per run: the GNU forms the scripts use (macOS's BSD tools have none of them)."""
    with tempfile.TemporaryDirectory() as scratch:
        env = dict(os.environ)
        if IS_WINDOWS:
            env["PATH"] = str(Path(exe).parent) + os.pathsep + env.get("PATH", "")
        probe = subprocess.run([exe, "-c", _COREUTILS_PROBE, "probe", bash_path(Path(scratch))],
                               env=env, capture_output=True, timeout=30)
        return probe.returncode == 0


def require_bash() -> str:
    exe = git_bash()
    if exe is None:
        pytest.skip("the Linux installer scripts need bash (Git Bash on Windows)")
    if not _has_gnu_coreutils(exe):
        pytest.skip("the Linux installer scripts need GNU coreutils (realpath -m, mktemp -p, stat -c)")
    return exe


class Harness:
    """A scratch folder with the fakes; :meth:`install` and :meth:`uninstall` run a script."""

    def __init__(self, root: Path) -> None:
        self.bash = require_bash()
        self.root = root
        self.fakes = root / "fake-bin"
        self.fakes.mkdir()
        for name, text in _FAKES.items():
            write_tool(self.fakes / name, text)
        self.events = root / "events.log"
        for name in ("tmp", "proc"):
            (root / name).mkdir()
        # A readable /proc: the installer looks at its own entry first (#924).
        (root / "proc" / "self").mkdir()
        (root / "proc" / "self" / "exe").write_text("/usr/bin/bash", encoding="utf-8")

    def shown(self, path: Path) -> str:
        """``path`` as bash sees it."""
        return bash_path(path)

    def canonical(self, path: Path) -> str:
        """``readlink -f`` of ``path`` in bash: what the scripts see once it is resolved."""
        out = subprocess.run([self.bash, "-c", 'readlink -f -- "$1"', "x", self.shown(path)],
                             env=self._env(None, {}), capture_output=True, text=True, timeout=30, check=True)
        return out.stdout.strip()

    def add_launcher(self, prefix: Path) -> None:
        (prefix / LAUNCHER).parent.mkdir(parents=True, exist_ok=True)
        write_tool(prefix / LAUNCHER, FAKE_LAUNCHER)

    def add_process(self, pid: int, exe: str) -> None:
        """A fake ``/proc/<pid>`` whose executable is ``exe``."""
        (self.root / "proc" / str(pid)).mkdir()
        (self.root / "proc" / str(pid) / "exe").write_text(exe, encoding="utf-8")

    def add_login_profile(self, commands: str) -> None:
        """Shell commands the fake ``runuser -l`` runs first, as the account's login profile would."""
        write_tool(self.fakes / "runuser", _FAKES["runuser"].replace("  -l) ", f"  -l) {commands}\n"))

    def _env(self, sudo_user: Optional[str], extra: Dict[str, str]) -> Dict[str, str]:
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("SETHLANS_", "SUDO_", "STUB_")) and key not in ("USER_PWD", "STAT_TABLE")}
        parts = [str(self.fakes)] + ([str(Path(self.bash).parent)] if IS_WINDOWS else []) + [env.get("PATH", "")]
        env.update(PATH=os.pathsep.join(parts), EVENTS=self.events.as_posix(), USERS=USERS,
                   SCRATCH=self.shown(self.root))
        if sudo_user is not None:
            env["SUDO_USER"] = sudo_user
        env.update(extra)
        return env

    def _run(self, driver: str, script: str, args, sudo_user, extra, cwd=None, answers: str = "") -> Run:
        self.events.write_bytes(b"")
        proc = subprocess.run([self.bash, "-c", driver, "driver", script, *args], cwd=cwd,
                              env=self._env(sudo_user, extra), capture_output=True, timeout=60,
                              input=answers.encode())
        events = [line.rstrip(SEP).split(SEP) if SEP in line else [line]
                  for line in self.events.read_text(encoding="utf-8").splitlines() if line]
        return Run(proc.returncode, proc.stdout.decode("utf-8", "replace"),
                   proc.stderr.decode("utf-8", "replace"), events)

    def install(self, *args, sudo_user: Optional[str] = "alice", real_files: bool = False, cwd=None,
                **extra) -> Run:
        driver = 'source "$1"; shift; ' + _SCRATCH_PATHS + ("" if real_files else _STUB_FILES) + 'main "$@"'
        return self._run(driver, self.shown(INSTALL_SH), args, sudo_user, extra, cwd)

    def staging(self) -> Path:
        """An extracted .run: the scripts, a fake launcher and worker, the desktop entry."""
        folder = self.root / "staging"
        self.add_launcher(folder)
        (folder / "bin" / "worker").mkdir()
        write_tool(folder / "bin" / "worker" / "run_worker", "#!/bin/sh\nexit 0\n")
        for source in (INSTALL_SH, UNINSTALL_SH, COMMON_SH, LINUX_DIR / "sethlans.desktop"):
            shutil.copyfile(source, folder / source.name)
        (folder / "LICENSE.txt").write_text("GPL\n", encoding="utf-8")
        (folder / "version.json").write_text("{}\n", encoding="utf-8")
        return folder

    def scratch_install(self, name: str = "opt dir") -> Path:
        """An installed folder, as install_files leaves it, with a fake launcher; its path has a space."""
        folder = self.root / name / "sethlans"
        self.add_launcher(folder)
        for source in (UNINSTALL_SH, COMMON_SH):
            shutil.copyfile(source, folder / source.name)
        for entry in (MARKER, "LICENSE.txt", "version.json"):
            (folder / entry).write_text("x\n", encoding="utf-8")
        shutil.copyfile(folder / LAUNCHER, folder / "sethlans")
        return folder

    def uninstall(self, script: Path, *args, sudo_user: Optional[str] = "alice", answers: Optional[str] = None,
                  **extra) -> Run:
        """``answers``: what is typed; given, the script takes its input and stderr for a terminal."""
        terminal = "" if answers is None else "on_terminal() { return 0; }; "
        driver = 'source "$1"; shift; ' + _SCRATCH_PATHS + terminal + 'main "$@"'
        return self._run(driver, self.shown(script), args, sudo_user, extra, answers=answers or "")

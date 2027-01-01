# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``manager/sethlans.ini.example`` names only keys the code knows (issue #923).

No single list of the file's keys exists: each module reads its own. So the
keys are looked for in the code itself: a key counts as known when one module of
the manager, the launcher or ``shared`` holds its section and its name as whole
strings, written out or as a constant of ``shared.settings_file``. This shows
that the code knows the key, not that the value has an effect.
"""
import ast
import re
from pathlib import Path

from shared import settings_file

REPO_ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = REPO_ROOT / "manager" / "sethlans.ini.example"
SOURCES = ("manager/sethlans_manager", "manager/workers/services", "launcher", "shared")
SECTION_LINE = re.compile(r"(?:# )?\[(\w+)\]")
KEY_LINE = re.compile(r"(?:# )?([a-z_]+) =(?: .*)?")


def _example_keys() -> set[tuple[str, str]]:
    """Every ``(section, key)`` of the example, commented out or not."""
    keys, section = set(), None
    for line in EXAMPLE.read_text(encoding="utf-8").splitlines():
        if found := SECTION_LINE.fullmatch(line):
            section = found[1]
        elif found := KEY_LINE.fullmatch(line):
            keys.add((section, found[1]))
    return keys


def _strings(path: Path) -> set[str]:
    """The whole strings in a module, ``settings_file`` constants it names included."""
    found = set()
    for node in ast.walk(ast.parse(path.read_bytes())):
        if isinstance(node, ast.Constant):
            found.add(node.value)
        elif isinstance(node, (ast.Name, ast.Attribute)):
            name = node.id if isinstance(node, ast.Name) else node.attr
            if name.startswith(("SECTION_", "KEY_")):
                found.add(getattr(settings_file, name, None))
    return {value for value in found if isinstance(value, str)}


def test_example_settings_file_names_only_keys_the_code_knows():
    """#923: ``public_port``, ``caddy_loopback_port`` and ``caddyfile_path`` stood there and nothing read them."""
    unknown = _example_keys()
    assert {("server", "port"), ("database", "engine"), ("first_admin", "username")} <= unknown  # the file was parsed
    modules = [path for folder in SOURCES for path in (REPO_ROOT / folder).rglob("*.py")]
    while unknown and modules:
        strings = _strings(modules.pop())
        unknown = {(section, key) for section, key in unknown if not {section, key} <= strings}
    assert unknown == set()

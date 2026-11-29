# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The shipped macOS Info.plist agrees with ``launcher.spec`` (AC-21, OQ-10).

``packaging/macos/build_dmg.sh`` replaces the ``Contents/Info.plist`` that
PyInstaller's ``BUNDLE`` writes with ``packaging/macos/Info.plist.template``.
The template is what ships in the DMG; the spec's ``info_plist`` only reaches
the raw ``dist/Sethlans.app``. When the owner decided the launcher app is
menu-bar only (chunk 7 Q2: ``LSUIElement`` True, no Dock tile), only the spec
changed at first, so the DMG kept the Dock tile. These tests keep the two
files from drifting apart again.

The template is read with ``plistlib`` and the spec with ``ast``, so no
PyInstaller is needed.
"""

from __future__ import annotations

import ast
import plistlib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PLIST_TEMPLATE = REPO_ROOT / "packaging" / "macos" / "Info.plist.template"
LAUNCHER_SPEC = REPO_ROOT / "packaging" / "pyinstaller" / "launcher.spec"


@pytest.fixture(scope="module")
def template() -> dict:
    with PLIST_TEMPLATE.open("rb") as handle:
        return plistlib.load(handle)


@pytest.fixture(scope="module")
def bundle_call() -> ast.Call:
    tree = ast.parse(LAUNCHER_SPEC.read_text(encoding="utf-8"))
    calls = [node for node in ast.walk(tree)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "BUNDLE"]
    assert len(calls) == 1, "launcher.spec must have exactly one BUNDLE(...) call"
    return calls[0]


def _keyword(call: ast.Call, name: str) -> ast.expr:
    return next(kw.value for kw in call.keywords if kw.arg == name)


@pytest.fixture(scope="module")
def spec_literals(bundle_call: ast.Call) -> dict:
    """The spec's ``info_plist`` entries whose values are literals (not ``_BUNDLE_VERSION``)."""
    plist = _keyword(bundle_call, "info_plist")
    assert isinstance(plist, ast.Dict), ast.unparse(plist)
    return {ast.literal_eval(key): ast.literal_eval(value)
            for key, value in zip(plist.keys, plist.values) if isinstance(value, ast.Constant)}


def test_template_is_menu_bar_only(template: dict) -> None:
    """Owner decision (chunk 7 Q2), AC-21/OQ-10: the shipped app has ``LSUIElement`` True,
    so the launcher shows no Dock tile."""
    assert template["LSUIElement"] is True


def test_template_matches_spec_lsuielement(template: dict, spec_literals: dict) -> None:
    """The DMG's plist and the spec's BUNDLE agree on ``LSUIElement``."""
    assert spec_literals["LSUIElement"] is True
    assert template["LSUIElement"] is spec_literals["LSUIElement"]


def test_template_matches_every_literal_spec_key(template: dict, spec_literals: dict) -> None:
    """Every literal key the spec sets has the same value in the template, so a change to
    one file without the other fails here rather than in the shipped app."""
    differing = {key: (value, template.get(key)) for key, value in spec_literals.items()
                 if template.get(key) != value}
    assert not differing, f"Info.plist.template differs from launcher.spec (spec, template): {differing}"


def test_template_matches_spec_bundle_identifier(template: dict, bundle_call: ast.Call) -> None:
    """``bundle_identifier=`` in the spec is ``CFBundleIdentifier`` in the template."""
    identifier = ast.literal_eval(_keyword(bundle_call, "bundle_identifier"))
    assert template["CFBundleIdentifier"] == identifier

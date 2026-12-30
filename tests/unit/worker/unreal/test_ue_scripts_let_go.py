# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scripts that run in Unreal hold none of its functions (#820). In UE 5.8.4 the type of such a function says that it
has a list of weak references, but the object ends before it. Python reads that list when it collects an object that
is still held at the end; what it finds there is left over from another object, and the warm-up crashed.
"""
import ast
import sys
import weakref

from sethlans_worker_agent.unreal_executor import job_dir
from tests.unit.worker.unreal.test_warmup_frame_limit import Editor


def test_nothing_of_unreal_is_held_when_the_script_quits_the_editor(monkeypatch, tmp_path):
    """#820: neither the function, which Unreal makes anew each time it is named, nor a loaded asset."""
    editor = Editor(monkeypatch, tmp_path)
    given, held = [], []

    class Asset:
        pass

    class Library:
        @property
        def finish_loading_before_screenshot(self):
            def function():
                editor.compile_all()
            given.append(weakref.ref(function))
            return function

    def asset():
        made = Asset()
        given.append(weakref.ref(made))
        return made
    unreal = editor.module()
    unreal.AutomationLibrary = Library()
    unreal.AssetRegistryHelpers.get_asset_registry().get_assets_by_class = \
        lambda path, recursive: [type('Data', (), {'get_asset': staticmethod(asset), 'package_name': '/Game/D'})]
    quit_editor = unreal.SystemLibrary.quit_editor

    def quitting():
        held.extend(ref() for ref in given if ref() is not None)
        quit_editor()
    unreal.SystemLibrary.quit_editor = quitting
    monkeypatch.setitem(sys.modules, 'unreal', unreal)
    result = editor.start().finish()
    assert result['ok'] is True and result['deformers'] == 1 and len(given) == 4  # an asset, the check, two calls
    assert held == []


def _kept_functions(tree):
    """``unreal.Class.function`` as a value that is stored or returned instead of called."""
    for node in ast.walk(tree):
        value = getattr(node, 'value', None) if isinstance(
            node, (ast.Assign, ast.AnnAssign, ast.NamedExpr, ast.Return)) else None
        values = [value] if value is not None else []
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            values = node.elts
        elif isinstance(node, ast.Dict):
            values = node.values
        for item in values:
            if (isinstance(item, ast.Attribute) and item.attr.islower() and isinstance(item.value, ast.Attribute)
                    and isinstance(item.value.value, ast.Name) and item.value.value.id == 'unreal'):
                yield ast.unparse(item)


def test_no_script_keeps_a_function_of_unreal():
    """#820."""
    assert list(_kept_functions(ast.parse('s["x"] = unreal.Library.do_it'))) == ['unreal.Library.do_it']
    kept = {path.name: list(_kept_functions(ast.parse(path.read_text(encoding='utf-8'))))
            for path in job_dir.SCRIPTS_SOURCE.glob('*.py')}
    assert job_dir.WARMUP_SCRIPT in kept and not any(kept.values())

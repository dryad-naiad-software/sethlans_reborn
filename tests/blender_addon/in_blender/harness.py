# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The small test harness the in-Blender cases run with (Blender's Python, no pytest).

A case script registers functions with ``@CASES.case`` (the docstring names
the requirement), calls ``CASES.run(result_path)`` at the end, and the
harness runs them in order and writes ``{"blender", "cases": [{"name",
"status", "detail"}]}``: ``pass``, ``fail`` (the assertion or the end of
the traceback) or ``skip`` (``Skip`` raised, with its reason).  ``run.py``
reads the file.  The add-on is installed as ``bl_ext.user_default.sethlans``
by the runner; ``enable()`` turns it on in the ``--factory-startup`` session.
"""

import importlib
import json
import sys
import traceback

import bpy

PACKAGE = "bl_ext.user_default.sethlans"
VERSION = tuple(bpy.app.version)


class Skip(Exception):
    """Raised by a case that does not apply here; the message is the reason."""


class Cases:
    def __init__(self):
        self.cases = []

    def case(self, func):
        self.cases.append(func)
        return func

    @staticmethod
    def _one(func):
        name = (func.__doc__ or func.__name__).strip().splitlines()[0]
        try:
            func()
        except Skip as exc:
            return {'name': name, 'status': 'skip', 'detail': str(exc)}
        except Exception:  # every failure is recorded and the next case runs
            return {'name': name, 'status': 'fail', 'detail': traceback.format_exc()[-1500:]}
        return {'name': name, 'status': 'pass', 'detail': ''}

    def run(self, result_path):
        results = [self._one(func) for func in self.cases]
        with open(result_path, 'w', encoding='utf-8') as handle:
            json.dump({'blender': bpy.app.version_string, 'cases': results}, handle, indent=1)


CASES = Cases()


def args():
    """The script's arguments after ``--``."""
    return sys.argv[sys.argv.index("--") + 1:]


def enable():
    """Enable the installed add-on; its top-level module."""
    bpy.ops.preferences.addon_enable(module=PACKAGE)
    return sys.modules[PACKAGE]


def disable():
    bpy.ops.preferences.addon_disable(module=PACKAGE)


def module(name):
    """``<add-on>.<name>``, e.g. ``module("glue.state")``."""
    return importlib.import_module(f"{PACKAGE}.{name}")


def expect(condition, message):
    if not condition:
        raise AssertionError(message)


def open_blend(path):
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False)

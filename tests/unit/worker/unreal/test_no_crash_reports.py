# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#730: no Unreal program the worker starts sends a crash report to Epic.

The launches are found, not listed: every public builder of ``command`` that
returns a ``UeLaunch``. Two source checks keep that complete: a ``UeLaunch``
is made in one place only, and only the process runner starts one.
"""
import ast
import inspect
from collections import Counter
from pathlib import Path

import pytest

from sethlans_worker_agent import unreal_executor
from sethlans_worker_agent.unreal_executor import command, user_state
from sethlans_worker_agent.unreal_executor.command import CommandError
from tests.unit.worker.unreal.test_command import (
    CACHE, EDITOR, JOB, MAP, MERGED, NO_REPORTS, QUEUE, UPROJECT, ZEN)

PACKAGE = Path(unreal_executor.__file__).parent
# One value per builder parameter; a builder with a new required one fails here until it gets a value.
VALUES = {'uproject': UPROJECT, 'script': JOB + r'\scripts\s.py', 'log_path': JOB + r'\logs\x.1.log',
          'params_path': JOB + r'\params.json', 'merged': MERGED, 'map_path': MAP, 'queue_asset': QUEUE}


def _builders():
    return {name: func for name, func in inspect.getmembers(command, inspect.isfunction)
            if not name.startswith('_') and inspect.signature(func).return_annotation is command.UeLaunch}


def _launches():
    """Every builder's launch, once plain and once per on/off option it has."""
    ctx = command.context_for(EDITOR, CACHE, 8668, graphics_adapter=1)
    found = {}
    for name, func in _builders().items():
        parameters = list(inspect.signature(func).parameters.values())[1:]
        required = {p.name: VALUES[p.name] for p in parameters if p.default is p.empty}
        found[name] = func(ctx, **required)
        for option in (p.name for p in parameters if p.default is False):
            found[f'{name}({option})'] = func(ctx, **required, **{option: True})
    return ctx, found


def _calls(path):
    """The name of every function called in a module."""
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
        if isinstance(node, ast.Call):
            yield getattr(node.func, 'id', getattr(node.func, 'attr', ''))


def _uses_subprocess(path):
    return any(isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
               and node.value.id in ('subprocess', 'helper_process')
               and node.attr in ('Popen', 'run', 'call', 'check_call', 'check_output')
               for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))))


def test_every_launch_turns_crash_reports_off_in_the_farm_profile():
    ctx, launches = _launches()
    assert {launch.phase for launch in launches.values()} == set(command.PHASES)
    for name, launch in launches.items():
        args = list(launch.args)
        assert [t for t in args if 'bsendunattendedbugreports' in t.lower()] == [NO_REPORTS], name
        assert args.count('-unattended') == 1, name  # the setting only decides unattended crashes
        assert args.index(NO_REPORTS) < args.index(ZEN[0]), name
        user_state.check_isolated_env(launch.env, ctx.profile)  # not the user's own Unreal settings


def test_no_launch_is_made_or_started_anywhere_else():
    modules = sorted(PACKAGE.rglob('*.py'))
    made = Counter(path.name for path in modules for name in _calls(path) if name == 'UeLaunch')
    assert made == {'command.py': 1}
    # process_start starts what process_runner gives it (Linux, macOS); user_state starts the worker's own Python
    # to check the profile folders, never Unreal, and that asks xdg-user-dir on Linux; kernel_log starts journalctl.
    starters = {path.name for path in modules if _uses_subprocess(path)}
    assert starters == {'process_runner.py', 'process_start.py', 'user_state.py', 'known_folder_probe.py',
                        'kernel_log.py'}


@pytest.mark.parametrize('mutate', [
    lambda a: a.remove(NO_REPORTS),
    lambda a: a.__setitem__(a.index(NO_REPORTS), NO_REPORTS.replace('False', 'True')),
    lambda a: a.insert(-1, NO_REPORTS.replace('False', 'True')),  # UE applies both; the last one wins
    lambda a: a.insert(3, '-INI:editorsettings:[X]:Y=1'),         # another EditorSettings value
    lambda a: a.remove('-unattended'),
], ids=['missing', 'on', 'turned-on-again', 'other-value', 'attended'])
def test_a_launch_that_could_send_a_report_is_refused(mutate):
    ctx, launches = _launches()
    args = list(launches['build_render'].args)
    command.validate_args(args, ctx, phase='render')
    mutate(args)
    with pytest.raises(CommandError, match='every launch must carry'):
        command.validate_args(args, ctx, phase='render')

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The environment of a UE start and its check (Unreal foundation FR-UE-18, FR-UE-27; #749 UL-ISO-1).

``system_table`` picks one of two rules:

* **Windows:** the worker's environment without a list of names
  (``env_cleanup.clean_env_for_unreal``), plus the farm profile's variables.
* **Linux:** built from nothing. A project runs its own code as the worker's
  account, and a list of names to remove would hand it every secret nobody
  thought of. Only the profile's variables, ``PATH``, the language, the time
  zone and the account name go in, and the job's parameter file.

``check`` is the refusal in front of every start (FR-UE-7). On Windows it
looks at the profile's variables; on Linux any name or value that ``build``
would not give is refused.
"""
import os
import sys
from typing import Dict, Mapping, Optional

from sethlans_worker_agent import env_cleanup
from sethlans_worker_agent.unreal_executor import system_table

BUNDLE_FOLDER = '_internal'  # where a packaged worker keeps its own libraries


class IsolationError(ValueError):
    """A UE launch environment is not the FR-UE-27 isolation environment."""


def isolation_env(profile) -> Dict[str, str]:
    """The variables that point into the farm profile ``profile`` (FR-UE-27)."""
    return system_table.current().isolation(str(profile))


def build(profile, params_path: Optional[str] = None, base_env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """The environment of a start in ``profile``. ``base_env`` stands for the worker's own environment."""
    record = system_table.current()
    if not record.clean_environment:
        env = env_cleanup.clean_env_for_unreal(params_path, base_env=base_env)
        env.update(isolation_env(profile))
        return env
    source = os.environ if base_env is None else base_env
    env = {name: value for name, value in source.items() if record.passed_variables.fullmatch(name)}
    path = _clean_path(source.get('PATH', ''), record)
    if path:
        env['PATH'] = path
    env.update(isolation_env(profile))
    if params_path is not None:
        env[env_cleanup.UNREAL_PARAMS_VAR] = str(params_path)
    return env


def _clean_path(value: str, record: system_table.SystemRecord) -> str:
    """The absolute folders of ``PATH`` outside the worker's own bundle."""
    paths = record.paths
    bundle = getattr(sys, '_MEIPASS', None)

    def kept(folder: str) -> bool:
        if not paths.isabs(folder) or BUNDLE_FOLDER in folder.split(paths.sep):
            return False
        return not bundle or not (paths.normpath(folder) + paths.sep).startswith(paths.normpath(bundle) + paths.sep)

    return paths.pathsep.join(folder for folder in value.split(paths.pathsep) if kept(folder))


def check(env: Mapping[str, str], profile, base_env: Optional[Mapping[str, str]] = None) -> None:
    """Raise ``IsolationError`` unless ``env`` is the isolation environment of ``profile``."""
    record = system_table.current()
    if record.clean_environment:
        _check_exact(env, build(profile, base_env=base_env), record)
        return
    upper = {key.upper(): value for key, value in env.items()}
    for name, expected in isolation_env(profile).items():
        if name not in upper:
            raise IsolationError(f"refusing to start Unreal without {name} in its environment (FR-UE-27)")
        if upper[name] != expected:
            raise IsolationError(f"refusing to start Unreal: {name} is not the farm profile (FR-UE-27)")


def _check_exact(env: Mapping[str, str], expected: Mapping[str, str], record: system_table.SystemRecord) -> None:
    for name in expected:
        if name not in env:
            raise IsolationError(f"refusing to start Unreal without {name} in its environment")
    for name, value in env.items():
        if name == env_cleanup.UNREAL_PARAMS_VAR:
            if not record.absolute_path.fullmatch(value):
                raise IsolationError(f"refusing to start Unreal: {name} is not a full path")
        elif name not in expected:
            raise IsolationError(f"refusing to start Unreal with {name} in its environment")
        elif value != expected[name]:
            raise IsolationError(f"refusing to start Unreal: {name} is not the value the farm gives")

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The checks of one project before a start on a system that is not Windows (#755).

``check_project`` is for every render, sound job and memory test, so that a
refused project never comes back as one that fits; ``check_code`` is the part
for a job that only lists the shots. Both read files only. A project whose
files hold something that cannot be judged is refused; a file that cannot be
read, the engine's or the project's, raises ``OSError``: that is this
computer's fault, not a refusal.

Every sentence leaves through ``_values``, clean and short, and few of them.
"""
import os
from dataclasses import dataclass, field
from typing import Dict, Iterable, Tuple

from sethlans_worker_agent.unreal_executor.system_record import IniEntry
from sethlans_worker_agent.unreal_executor.windows_values import plugin_check, ray_tracing, target_settings, windows_only
from sethlans_worker_agent.unreal_executor.windows_values.file_tree import FileTree, ProjectFileProblem
from sethlans_worker_agent.unreal_executor.windows_values.ini_layers import ConfigFiles
from sethlans_worker_agent.unreal_executor.windows_values.systems import LINUX, WINDOWS, ConfigSystem
from sethlans_worker_agent.unreal_executor.windows_values.wording import listed


@dataclass(frozen=True)
class ProjectValues:
    refusals: Tuple[str, ...] = ()                    # the first is the job's error text
    warnings: Tuple[str, ...] = ()
    for_every_card: bool = True                       # refused by its files; False: by the driver of the job's card
    entries: Tuple[IniEntry, ...] = ()   # for the one -ini:Engine: token of every start of the job
    ray_tracing: bool = False                         # the project needs it: ``log_checks.ray_tracing``
    ray_tracing_mode: str = ''
    sound_plugins: Dict[str, str] = field(default_factory=dict)   # ``log_checks.sound``

    @property
    def summary(self) -> str:
        """What was passed, for the job summary (``windows_values=``)."""
        return ';'.join(f"{key}={value}" for _section, key, value in self.entries)


def _trees(engine_root, uproject) -> Tuple[FileTree, FileTree, str]:
    project_dir, name = os.path.split(os.fspath(uproject))
    return FileTree(os.path.join(os.fspath(engine_root), 'Engine'), trusted=True), FileTree(project_dir), name


def _values(refusals: Iterable[str], warnings: Iterable[str] = (), **more) -> ProjectValues:
    return ProjectValues(refusals=listed(refusals), warnings=listed(warnings), **more)


def check_code(engine_root, uproject, target: ConfigSystem = LINUX) -> ProjectValues:
    """Only the project's code and plugins."""
    engine, project, name = _trees(engine_root, uproject)
    try:
        found = plugin_check.check(engine, project, name, target)
    except ProjectFileProblem as exc:
        return _values((exc.message,))
    return _values(found.refusals, found.warnings)


def check_project(engine_root, uproject, overrides: Iterable[Tuple[str, str]] = (), card=None,
                  target: ConfigSystem = LINUX) -> ProjectValues:
    """``engine_root``: the folder that holds ``Engine``; ``uproject``: the file in the job's work copy;
    ``overrides``: the job's merged CVars; ``card``: the job's card in the Vulkan map (``None``: not known)."""
    engine, project, name = _trees(engine_root, uproject)
    try:
        code = plugin_check.check(engine, project, name, target)
        files = ConfigFiles(engine, project, code.plugins)
        settings = target_settings.read(files, target)
        wanted = ray_tracing.wanted(files.branch(WINDOWS, target_settings.ENGINE), settings.ray_tracing_mode, overrides)
        driver = ray_tracing.driver_refusal(card) if wanted else ''
        by_files = (*code.refusals, *settings.refusals, *windows_only.refusals(files, target))
        return _values(
            (*by_files, *filter(None, (driver,))),
            (*code.warnings, *settings.warnings, *windows_only.warnings(files, target)),
            for_every_card=bool(by_files) or not driver, entries=tuple(settings.entries), ray_tracing=wanted,
            ray_tracing_mode=settings.ray_tracing_mode, sound_plugins=settings.sound_plugins)
    except ProjectFileProblem as exc:
        return _values((exc.message,))

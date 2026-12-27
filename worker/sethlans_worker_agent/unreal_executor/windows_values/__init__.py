# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What a project would use on Windows, on a worker with another system (#755).

Unreal on Linux does not read a project's Windows files, reads platform
settings from its own section and applies its own engine defaults after the
project. This package works out what differs, so that a render there looks
and sounds as on Windows, or is refused with a plain reason:

* ``check.check_project``: the ini entries to pass, the refusals and the
  warnings for one project (before the start);
* ``check.check_code``: only the part shot discovery needs (code, plugins);
* ``log_lines.LogReader`` and ``log_checks``: what a finished start says
  about the shader model, ray tracing, the denoiser, sound plugins, videos;
* ``forged_lines``: whether a project file could fake such log lines.

``project_check`` and ``picture_check`` use them for a job, ``adapter_marker``
the last one.

Nothing here starts a program or asks which system it runs on: the systems
are records (``systems``), the folders and the card are arguments. The lists
of keys belong to Unreal 5.8.4 (``key_table``).
"""

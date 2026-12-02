# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Zip rules shared by the manager and the worker (Blender scenes SC-ZIP-1):
name rules (``zip_rules``), the EOCD pre-check (``zip_precheck``), the
central-directory scan (``zip_scan``) and the scene-zip rule set
(``scene_zip``, SC-ZIP-2). Standard library and ``shared.unreal.unc`` only;
no Django and no worker import.
"""

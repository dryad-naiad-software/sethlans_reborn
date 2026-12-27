# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Ray tracing: wanted by the project, and there with this driver (#755, UL-PIC-3)."""
from types import SimpleNamespace

import pytest

from ._projects import RENDERER, WIN

RADV, AMDVLK, AMD_OWN, NVIDIA = 3, 2, 1, 4
ON = RENDERER + 'r.RayTracing=True\n'


def _version(major, minor=0, patch=0):
    return major << 22 | minor << 12 | patch


def _card(driver_id, driver_version):
    return SimpleNamespace(driver_id=driver_id, driver_version=driver_version)


OLD_RADV = _card(RADV, _version(25, 3, 9))


@pytest.mark.parametrize('card, start', [
    (OLD_RADV, "Ray tracing is off with this graphics driver (Mesa 25.3.9). Update Mesa to 26 or newer, or render this "
               "project on another computer."),
    (_card(RADV, _version(26) - 1), "Ray tracing is off with this graphics driver (Mesa 25."),
    (_card(RADV, _version(26)), None),
    (_card(AMDVLK, _version(99)), "Ray tracing is off with this graphics driver (AMD's own"),
    (_card(AMD_OWN, 0), "Ray tracing is off with this graphics driver (AMD's own"),
    (_card(NVIDIA, _version(1)), None),
    (_card(0, 0), None),     # unknown is not old: the log decides
    (None, None),
])
def test_a_driver_without_ray_tracing_refuses_before_the_start(world, card, start):
    """UL-PIC-3: by driver and version; an unknown driver is not judged."""
    result = world.check(ON, card=card)
    assert result.ray_tracing
    assert [text.startswith(start) for text in result.refusals] == ([True] if start else [])


@pytest.mark.parametrize('ini, overrides, wanted', [
    ('', [], False),
    (ON, [('R.RAYTRACING', '0')], False),
    (ON, [('r.Other', '0')], True),
    ('', [('r.RayTracing', '1')], True),
    (ON + '[SystemSettings]\nr.RayTracing=0\n', [], False),      # the stronger section
    (ON + WIN + 'RayTracingMode=Inline\n', [], True),
    (ON + WIN + 'RayTracingMode=Disabled\n', [], False),
    (ON + WIN + 'bEnableRayTracing=False\n', [], False),
])
def test_when_the_project_needs_ray_tracing(world, ini, overrides, wanted):
    """UL-PIC-3: the ini setting, then the job's own CVars, and the platform's mode."""
    result = world.check(ini, overrides=overrides, card=OLD_RADV)
    assert (result.ray_tracing, bool(result.refusals)) == (wanted, wanted)

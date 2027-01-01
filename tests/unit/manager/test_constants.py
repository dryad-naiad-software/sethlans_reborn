# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for manager/workers/constants.py.

The values of the enums are field choices: a changed one shows as a missing
migration (``test_makemigrations_is_clean``). Here are the strings no model
holds: the ``render_settings`` keys, which are Blender's own names.
"""

from workers.constants import RenderSettings, TilingConfiguration, WORKER_STALENESS_SECONDS


# ---- TilingConfiguration ----

class TestTilingConfiguration:
    def test_parseable_grid_values(self):
        """All non-NONE values must parse as NxN integers."""
        for choice_val, _label in TilingConfiguration.choices:
            if choice_val == "NONE":
                continue
            parts = choice_val.split("x")
            assert len(parts) == 2
            x, y = int(parts[0]), int(parts[1])
            assert x > 0
            assert y > 0


# ---- RenderSettings keys ----

class TestRenderSettings:
    def test_resolution_keys(self):
        assert RenderSettings.RESOLUTION_X == "render.resolution_x"
        assert RenderSettings.RESOLUTION_Y == "render.resolution_y"

    def test_engine_key(self):
        assert RenderSettings.RENDER_ENGINE == "render.engine"

    def test_samples_key(self):
        assert RenderSettings.SAMPLES == "cycles.samples"

    def test_border_keys_exist(self):
        assert hasattr(RenderSettings, "BORDER_MIN_X")
        assert hasattr(RenderSettings, "BORDER_MAX_X")
        assert hasattr(RenderSettings, "BORDER_MIN_Y")
        assert hasattr(RenderSettings, "BORDER_MAX_Y")

    def test_cycles_device_key(self):
        assert RenderSettings.CYCLES_DEVICE == "cycles.device"

    def test_all_keys_are_dot_separated(self):
        """Every setting key should be 'namespace.property' format."""
        for attr in dir(RenderSettings):
            if attr.startswith("_"):
                continue
            val = getattr(RenderSettings, attr)
            assert "." in val, f"{attr}={val} is not dot-separated"


# ---- WORKER_STALENESS_SECONDS ----

def test_worker_staleness_seconds():
    assert WORKER_STALENESS_SECONDS == 90

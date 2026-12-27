# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The worker's Vulkan driver texts against the manager's own field (UL-CARD-5)."""
import pytest

from sethlans_worker_agent.unreal_executor.vulkan_launch import driver_text
from workers.serializers.machine_report_fields import DriverVersionField


@pytest.mark.parametrize('driver_info', ['Mesa 26.2.4-arch1.1', '615.71.10', 'Mesa 24.0.9-0ubuntu0.3 (LLVM 17.0.6)'])
def test_the_manager_takes_the_drivers_text(driver_info):
    """UL-CARD-5: a memory report is not refused, nor its driver lost, because of the text's spaces."""
    text = driver_text(driver_info)
    assert DriverVersionField().run_validation(text) == text

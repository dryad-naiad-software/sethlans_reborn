# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``hardware_detection.get_system_info``: the full-registration payload (BS-WK-8)."""
from sethlans_worker_agent import hardware_detection
from sethlans_worker_agent.tool_manager import tool_manager_instance


def test_full_registration_reports_the_blender_platform(mocker):
    """BS-WK-8: full registration sends ``blender_platform`` = ``current_platform_id()``, the build the
    manager keeps for this worker."""
    mocker.patch.object(tool_manager_instance, 'scan_for_local_blenders', return_value=[])
    for name in ('detect_gpu_devices', 'get_gpu_device_details', 'get_cpu_name'):
        mocker.patch.object(hardware_detection, name, return_value=None)
    mocker.patch.object(hardware_detection, 'current_platform_id', return_value='windows-arm64')

    info = hardware_detection.get_system_info()

    assert info['blender_platform'] == 'windows-arm64'


def test_payload_reports_the_address_at_call_time(mocker):
    """#389: a worker started before its network was up reports the address it gets later."""
    mocker.patch.object(tool_manager_instance, 'scan_for_local_blenders', return_value=[])
    for name in ('detect_gpu_devices', 'get_gpu_device_details', 'get_cpu_name'):
        mocker.patch.object(hardware_detection, name, return_value=None)
    mocker.patch.object(hardware_detection, 'primary_ipv4', side_effect=[None, '192.0.2.10'])

    assert hardware_detection.get_system_info()['ip_address'] == '127.0.0.1'
    assert hardware_detection.get_system_info()['ip_address'] == '192.0.2.10'


def test_payload_carries_the_software_version(mocker):
    """FR-VC-2: the system-info payload (both heartbeats) carries ``software_version`` = ``get_version()``."""
    mocker.patch.object(tool_manager_instance, 'scan_for_local_blenders', return_value=[])
    for name in ('detect_gpu_devices', 'get_gpu_device_details', 'get_cpu_name'):
        mocker.patch.object(hardware_detection, name, return_value=None)
    mocker.patch.object(hardware_detection, 'get_version', return_value='9.8.7')

    assert hardware_detection.get_system_info()['software_version'] == '9.8.7'

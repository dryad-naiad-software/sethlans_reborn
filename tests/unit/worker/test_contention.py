# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Unit tests for worker/sethlans_worker_agent/idle_detection/contention.py.

Covers GPU and CPU contention checks (FR-2):
- NVIDIA nvidia-smi calls and the AMD driver's load in sysfs
- CPU rolling 3-sample average via psutil
- Threshold logic and graceful degradation
"""
import collections
from unittest.mock import MagicMock

import pytest

from sethlans_worker_agent.cards import os_probe_linux
from sethlans_worker_agent.idle_detection import contention
from tests.unit.worker.gpu_memory._linux_fakes import AMD, NVIDIA, make_host

MODULE = 'sethlans_worker_agent.idle_detection.contention'


@pytest.fixture(autouse=True)
def _reset_cpu_samples():
    """Clear the module-level _cpu_samples deque between tests."""
    contention._cpu_samples.clear()
    yield
    contention._cpu_samples.clear()


class TestGpuContention:
    """FR-2a: GPU utilization threshold checks."""

    def test_nvidia_above_threshold_returns_true(self, mocker):
        """nvidia-smi reports 25% -> above 20% threshold."""
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "25\n"
        mocker.patch(f'{MODULE}.subprocess.run', return_value=mock_result)
        mocker.patch(f'{MODULE}.sys.platform', 'linux')
        from sethlans_worker_agent.idle_detection.contention import (
            check_gpu_contention,
        )
        assert check_gpu_contention(threshold_pct=20) is True

    def test_nvidia_below_threshold_returns_false(self, mocker):
        """nvidia-smi reports 15% -> below 20% threshold."""
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "15\n"
        mocker.patch(f'{MODULE}.subprocess.run', return_value=mock_result)
        mocker.patch(f'{MODULE}.sys.platform', 'linux')
        from sethlans_worker_agent.idle_detection.contention import (
            check_gpu_contention,
        )
        assert check_gpu_contention(threshold_pct=20) is False

    def test_nvidia_at_threshold_returns_false(self, mocker):
        """Exactly at threshold -> not above, returns False."""
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "20\n"
        mocker.patch(f'{MODULE}.subprocess.run', return_value=mock_result)
        mocker.patch(f'{MODULE}.sys.platform', 'linux')
        from sethlans_worker_agent.idle_detection.contention import (
            check_gpu_contention,
        )
        assert check_gpu_contention(threshold_pct=20) is False

    def test_multi_gpu_any_above_triggers(self, mocker):
        """Multiple GPUs: any one above threshold -> True."""
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "10\n55\n5\n"
        mocker.patch(f'{MODULE}.subprocess.run', return_value=mock_result)
        mocker.patch(f'{MODULE}.sys.platform', 'linux')
        from sethlans_worker_agent.idle_detection.contention import (
            check_gpu_contention,
        )
        assert check_gpu_contention(threshold_pct=20) is True

    def test_macos_skips_gpu_check(self, mocker):
        """macOS: GPU contention always returns False."""
        mocker.patch(f'{MODULE}.sys.platform', 'darwin')
        from sethlans_worker_agent.idle_detection.contention import (
            check_gpu_contention,
        )
        assert check_gpu_contention() is False


@pytest.fixture
def linux_host(mocker, monkeypatch):
    """A Linux computer with an in-memory sysfs, no ``nvidia-smi`` and no ``rocm-smi``."""
    fake = make_host(mocker, monkeypatch)
    mocker.patch.object(os_probe_linux, 'probe', side_effect=fake.probe)
    mocker.patch(f'{MODULE}.subprocess.run', side_effect=FileNotFoundError)
    mocker.patch(f'{MODULE}.sys.platform', 'linux')
    return fake


class TestAmdLoad:
    """#839: the load of an AMD card comes from the driver, without ``rocm-smi``."""

    @pytest.mark.parametrize('loads, busy', [
        (['51'], True), (['50'], False),  # at least 50 % for AMD, although 20 is asked for
        (['3', '100'], True),             # any card counts
        ([None, '100'], True),            # one without the file does not hide the next
        ([None], False), (['101'], False), (['n/a'], False), ([], False),  # not known
    ])
    def test_load_from_the_driver(self, linux_host, loads, busy):
        """#839: a busy card is seen; a load that cannot be read counts as not busy."""
        for number, load in enumerate(loads, start=1):
            linux_host.card(f'0000:0{number}:00.0', AMD, files={'gpu_busy_percent': load} if load else {})
        assert contention.check_gpu_contention(20) is busy

    @pytest.mark.parametrize('status, busy', [('suspended', False), ('active', True)])
    def test_a_sleeping_card_is_not_woken(self, linux_host, status, busy):
        """#839: reading the load of a sleeping card can wake it, so it is not read."""
        card = linux_host.card('0000:03:00.0', AMD, files={'power/runtime_status': status, 'gpu_busy_percent': '99'})
        assert contention.check_gpu_contention(20) is busy
        read = [call.args[0] for call in os_probe_linux.read_text.call_args_list]
        assert (f'{card}/gpu_busy_percent' in read) is busy

    def test_the_built_in_chip_beside_an_nvidia_card_does_not_count(self, linux_host):
        """#839: also when ``nvidia-smi`` gives no answer, the computer looks no busier than before."""
        linux_host.card('0000:01:00.0', NVIDIA)
        linux_host.card('0000:0c:00.0', AMD, files={'gpu_busy_percent': '99'})
        assert contention.check_gpu_contention(20) is False

    def test_an_unreadable_card_list_is_not_busy(self, linux_host):
        """#839: no card list, no answer and no crash."""
        linux_host.listable = False
        assert contention.check_gpu_contention(20) is False

    def test_windows_does_not_look_for_amd_cards(self, linux_host, mocker):
        """#839: there is no sysfs on Windows."""
        mocker.patch(f'{MODULE}.sys.platform', 'win32')
        assert contention.check_gpu_contention(20) is False
        assert linux_host.probes == []


class TestCpuContention:
    """FR-2b: CPU rolling 3-sample average."""

    def test_fewer_than_3_samples_returns_false(self, mocker):
        """Fewer than 3 samples -> no contention (insufficient data)."""
        mocker.patch(f'{MODULE}.psutil.cpu_percent', return_value=90.0)
        from sethlans_worker_agent.idle_detection.contention import (
            check_cpu_contention,
        )
        assert check_cpu_contention(70) is False  # 1 sample
        assert check_cpu_contention(70) is False  # 2 samples

    def test_three_samples_above_threshold(self, mocker):
        """3 samples averaging above threshold -> True."""
        values = iter([80.0, 75.0, 90.0])  # avg = 81.67
        mocker.patch(f'{MODULE}.psutil.cpu_percent', side_effect=values)
        from sethlans_worker_agent.idle_detection.contention import (
            check_cpu_contention,
        )
        check_cpu_contention(70)  # 1
        check_cpu_contention(70)  # 2
        assert check_cpu_contention(70) is True  # 3: avg > 70

    def test_three_samples_below_threshold(self, mocker):
        """3 samples averaging below threshold -> False."""
        values = iter([50.0, 60.0, 40.0])  # avg = 50
        mocker.patch(f'{MODULE}.psutil.cpu_percent', side_effect=values)
        from sethlans_worker_agent.idle_detection.contention import (
            check_cpu_contention,
        )
        check_cpu_contention(70)
        check_cpu_contention(70)
        assert check_cpu_contention(70) is False

    def test_rolling_window_drops_old_samples(self, mocker):
        """deque(maxlen=3) drops oldest sample on 4th call."""
        values = iter([90.0, 90.0, 90.0, 10.0])
        mocker.patch(f'{MODULE}.psutil.cpu_percent', side_effect=values)
        from sethlans_worker_agent.idle_detection.contention import (
            check_cpu_contention,
        )
        check_cpu_contention(70)  # [90]
        check_cpu_contention(70)  # [90, 90]
        check_cpu_contention(70)  # [90, 90, 90] avg=90 > 70
        # 4th call: deque becomes [90, 90, 10], avg=63.3 < 70
        assert check_cpu_contention(70) is False

    def test_separate_deque_not_shared(self):
        """FR-2b: _cpu_samples is a separate deque(maxlen=3)."""
        from sethlans_worker_agent.idle_detection.contention import (
            _cpu_samples,
        )
        assert isinstance(_cpu_samples, collections.deque)
        assert _cpu_samples.maxlen == 3


class TestNvidiaComputePids:
    """FR-4a: the programs on an NVIDIA card; None (not an empty list) when that cannot be told."""

    @pytest.mark.parametrize('answer', [FileNotFoundError, [MagicMock(returncode=9, stdout='')]])
    def test_no_answer_is_none(self, mocker, answer):
        mocker.patch(f'{MODULE}.subprocess.run', side_effect=answer)
        mocker.patch(f'{MODULE}.sys.platform', 'linux')
        from sethlans_worker_agent.idle_detection.contention import nvidia_compute_pids
        assert nvidia_compute_pids() is None

    def test_macos_does_not_ask(self, mocker):
        run = mocker.patch(f'{MODULE}.subprocess.run')
        mocker.patch(f'{MODULE}.sys.platform', 'darwin')
        from sethlans_worker_agent.idle_detection.contention import nvidia_compute_pids
        assert nvidia_compute_pids() is None
        run.assert_not_called()

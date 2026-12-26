# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A broken Blender install does not block every later GPU check (#255).

The periodic check asks the Blender that produced the GPU list in use. When
its detection failed three checks in a row, the next check asks another
installed version, one per check, and the known rule decides whether that one
is adopted.
"""
import json
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import hardware_detection
from sethlans_worker_agent.capacity import WorkerCapacity, card_check, drift, rebuild
from sethlans_worker_agent.tool_manager import tool_manager_instance
from tests.unit.worker._card_check_env import CardEnv
from tests.unit.worker.executors._fakes import profile

BROKEN = 'no list'
OTHER_CARD = json.dumps([{'index': 0, 'name': 'Other', 'type': 'CUDA', 'id': 'CUDA_Other_0000:09:00'}])


@pytest.fixture
def env(mocker, monkeypatch, tmp_path):
    """4.5.9 produced the list in use; 5.1.0 and 5.0.1 are installed too. ``outputs`` is what each prints."""
    machine = CardEnv(monkeypatch, count=1)
    monkeypatch.setattr(card_check, 'detect_physical_gpus_now', drift.detect_physical_gpus_now)
    good = json.dumps(machine.blender_records())
    outputs, asked = {'4.5.9': good, '5.1.0': good, '5.0.1': good}, []
    paths = {}
    for version in outputs:
        paths[version] = tmp_path / f'blender-{version}-linux-x64' / 'blender'
        paths[version].parent.mkdir()
        paths[version].write_text('')

    def run(command, **_kwargs):
        version = next(v for v, path in paths.items() if str(path) == command[0])
        asked.append(version)
        return mocker.MagicMock(stdout=outputs[version])

    mocker.patch.object(tool_manager_instance, 'scan_for_local_blenders',
                        side_effect=lambda: [{'version': v, 'platform': 'linux-x64'} for v in paths])
    mocker.patch.object(tool_manager_instance, 'get_blender_executable_path',
                        side_effect=lambda v: str(paths[v]) if paths[v].is_file() else None)
    mocker.patch('sethlans_worker_agent.blender_process.run', side_effect=run)
    monkeypatch.setattr(hardware_detection, '_gpu_details_blender_exe', str(paths['4.5.9']))
    cap = WorkerCapacity(profile(gpu_slot_count=1))

    def check(times=1):
        """The versions asked and the outcomes of the next ``times`` checks."""
        asked.clear()
        outcomes = [cap.assert_gpu_list_unchanged() for _ in range(times)]
        return list(asked), outcomes

    return SimpleNamespace(outputs=outputs, paths=paths, check=check, machine=machine,
                           remembered=lambda: hardware_detection._gpu_details_blender_exe)


def _nothing_changed(env):
    return env.machine.alerts() == [] and rebuild.pending() is False


def test_after_three_failures_the_next_version_is_asked_and_adopted(env):
    """#255: it offers every card in use, so the later checks run with it."""
    env.outputs['4.5.9'] = BROKEN

    assert env.check(3) == (['4.5.9'] * 3, [drift.DETECTION_FAILED] * 3)
    assert env.remembered() == str(env.paths['4.5.9'])
    assert env.check(2) == (['5.1.0'] * 2, [None] * 2)

    assert env.remembered() == str(env.paths['5.1.0'])
    assert _nothing_changed(env)


def test_a_check_that_works_resets_the_count(env):
    """#255: only failures in a row count."""
    env.outputs['4.5.9'], good = BROKEN, env.outputs['4.5.9']
    env.check(2)
    env.outputs['4.5.9'] = good
    env.check()
    env.outputs['4.5.9'] = BROKEN

    assert env.check(3)[0] == ['4.5.9'] * 3


def test_a_version_without_the_card_in_use_is_not_adopted(env):
    """#255, #253: another version may name devices differently; the card stays and the first one is asked again."""
    env.outputs.update({'4.5.9': BROKEN, '5.1.0': OTHER_CARD})

    assert env.check(5)[0] == ['4.5.9'] * 3 + ['5.1.0', '4.5.9']

    assert env.remembered() == str(env.paths['4.5.9'])
    assert _nothing_changed(env)


def test_a_failing_fallback_is_passed_over_too(env):
    """#255: the remembered Blender is gone and the newest install is broken."""
    env.paths['4.5.9'].unlink()
    env.outputs['5.1.0'] = BROKEN

    assert env.check(4)[0] == ['5.1.0'] * 3 + ['5.0.1']
    assert env.remembered() == str(env.paths['5.0.1'])


def test_when_every_version_fails_the_round_starts_again(env):
    """#255: a passed over install is asked again once none is left (a driver update fails them all for a while)."""
    env.outputs.update(dict.fromkeys(env.outputs, BROKEN))

    asked, outcomes = env.check(10)

    assert asked == ['4.5.9'] * 3 + ['5.1.0'] * 3 + ['5.0.1'] * 3 + ['4.5.9']
    assert outcomes == [drift.DETECTION_FAILED] * 10
    assert _nothing_changed(env)

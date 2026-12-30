# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Why Blender offers no graphics card reaches the worker's log (#827)."""
import logging
import subprocess
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import blender_output, gpu_probe
from sethlans_worker_agent.cards import inventory
from tests.unit.worker.cards._card_ids import (
    KEY_5090, KEY_XT_03, KEY_XT_23, RTX_5090_OPTIX, RX_7900_XT_03, blender, os_card, two_xt_os_cards,
)

LOADER_ERROR = 'blender: error while loading shared libraries: libXi.so.6: cannot open shared object file'
HIP_ERROR = 'HIP hipInit: no ROCm-capable device is detected'
CARDS = (os_card(KEY_5090, 'a card'),)
PROGRESS = '[2026-01-02 03:04:0{0},123] [INFO] [detect_gpus] Detection complete. Found 0 GPU(s).\n'


@pytest.fixture
def run(mocker):
    return mocker.patch.object(gpu_probe.blender_process, 'run')


def _warnings(caplog):
    return [record.getMessage() for record in caplog.records
            if record.name == blender_output.__name__ and record.levelno == logging.WARNING]


def _worked(run, stderr, stdout=''):
    run.return_value = SimpleNamespace(stdout=stdout + '[]\n', stderr=stderr)
    assert gpu_probe.detect('blender') == []


class TestFailedDetection:

    @pytest.mark.parametrize('error', [
        subprocess.CalledProcessError(127, 'blender', output='', stderr=LOADER_ERROR + '\n'),
        subprocess.TimeoutExpired('blender', 90, output=b'', stderr=LOADER_ERROR.encode() + b'\n'),  # bytes on POSIX
        subprocess.CalledProcessError(1, 'blender', output=LOADER_ERROR, stderr=''),
    ], ids=['exit-code', 'timeout', 'only-stdout'])
    def test_what_blender_wrote_is_a_warning(self, run, caplog, error):
        """#827: only the exit code was kept."""
        run.side_effect = error

        with pytest.raises(gpu_probe.GpuDetectionError):
            gpu_probe.detect('blender')

        [warning] = _warnings(caplog)
        assert LOADER_ERROR in warning

    @pytest.mark.parametrize('stdout', ['no list here\n', '[{"index": 0}]\n'])
    def test_an_unusable_answer_too(self, run, caplog, stdout):
        """#827: Blender ended well, but gave no usable list."""
        run.return_value = SimpleNamespace(stdout=stdout, stderr=HIP_ERROR)

        with pytest.raises(gpu_probe.GpuDetectionError):
            gpu_probe.detect('blender')

        [warning] = _warnings(caplog)
        assert HIP_ERROR in warning


class TestLastLines:

    def test_bounded_and_the_last_ones(self):
        """#827: bounded in lines and in length, however much Blender wrote."""
        lines = blender_output.last_lines('ERROR x\n' * 50, '\n'.join(f'{n} ' + 'x' * 5000 for n in range(500)))

        assert len(lines) == blender_output.MAX_LINES
        assert lines[-1].startswith('499 ')
        assert max(map(len, lines)) <= blender_output.MAX_LINE_CHARS

    def test_no_control_characters(self):
        """#827: nothing in the output can colour, rewrite or forge the log."""
        [line] = blender_output.last_lines('', '\x1b[31mbad\x1b[0m\x07 \x00\u202eend \u00e9\n\n \t\n')

        assert line.split() == ['bad', 'end', '\\xe9'] and line.isprintable()


class TestCardNotOffered:

    def test_logged_once_for_the_same_lines(self, run, caplog):
        """#827: the page joins the card list at every refresh; a new detection writes new times and addresses."""
        for n in range(2):
            _worked(run, PROGRESS.format(n) + f'00:0{n}.123  {HIP_ERROR} at 0x7f{n}0\n')
            for _refresh in range(3):
                inventory.build(CARDS, [], '4.5.8', platform_name='win32')

        [warning] = _warnings(caplog)
        assert HIP_ERROR in warning and KEY_5090 in warning
        assert 'Detection complete' not in warning

    def test_blender_5_writes_its_faults_to_stdout(self, run, caplog):
        """#827: only the lines about a fault are taken from there."""
        fault = 'WARNING HIPEW initialization failed: Error opening HIP dynamic library'
        _worked(run, '', f'Blender 5.0.1\n00:00.312  cycles           | {fault}\nBlender quit\n')
        inventory.build(CARDS, [], '5.0.1', platform_name='win32')

        [warning] = _warnings(caplog)
        assert fault in warning
        assert 'Blender quit' not in warning and '[]' not in warning

    def test_other_lines_are_logged_again(self, run, caplog):
        """#827: another reason is news."""
        for text in (HIP_ERROR, LOADER_ERROR):
            _worked(run, text)
            inventory.build(CARDS, [], '4.5.8', platform_name='win32')

        assert [HIP_ERROR in line for line in _warnings(caplog)] == [True, False]

    def test_nothing_when_every_card_is_offered_or_blender_was_silent(self, run, caplog):
        """#827: no noise on a healthy worker."""
        _worked(run, PROGRESS.format(1))
        inventory.build(CARDS, [], '4.5.8', platform_name='win32')
        _worked(run, HIP_ERROR)
        inventory.build(CARDS, [blender(RTX_5090_OPTIX, 'OPTIX', 'a card')], '4.5.8', platform_name='win32')

        assert _warnings(caplog) == []

    def test_a_missing_twin_is_logged(self, run, caplog):
        """#827: one of two AMD cards works; the other is a fault, and only it is named."""
        _worked(run, HIP_ERROR)
        inventory.build(two_xt_os_cards(), [blender(RX_7900_XT_03, 'HIP', 'x')], '4.5.8', platform_name='linux')

        [warning] = _warnings(caplog)
        assert HIP_ERROR in warning and KEY_XT_23 in warning and KEY_XT_03 not in warning

    def test_an_amd_card_beside_a_working_nvidia_card_is_not(self, run, caplog):
        """#827: mostly graphics in the processor, which nobody renders on."""
        _worked(run, HIP_ERROR)
        os_cards = (os_card(KEY_5090, 'NVIDIA GeForce', 0x10DE, 0x2B85), os_card(KEY_XT_03, 'AMD Radeon', 0x1002, 1))
        inventory.build(os_cards, [blender(RTX_5090_OPTIX, 'OPTIX', 'x')], '4.5.8', platform_name='linux')

        assert _warnings(caplog) == []

    def test_the_note_never_holds_blenders_output(self, run):
        """#827: the note goes to the manager; Blender's output can name folders of the user."""
        _worked(run, 'cannot open /home/somebody/lib')

        inv = inventory.build((os_card(KEY_XT_03, 'x', 0x1002, 1),), [], '4.5.8', platform_name='linux')

        assert 'somebody' not in inv.cards[0].note

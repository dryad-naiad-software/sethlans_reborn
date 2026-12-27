# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The card map: a bounded child, an untrusted answer, and one entry per card (UL-CARD-2, UL-CARD-3)."""
import json
import os
import subprocess
import sys

import pytest

from sethlans_worker_agent.cards import vulkan_map
from sethlans_worker_agent.cards.vulkan_map import NO_DRIVER, NO_LIBRARY, NOT_READABLE

LEFT, RIGHT = 'pci:0000:03:00.0', 'pci:0000:23:00.0'


def record(index=0, pci=(0, 0x23, 0, 0), **changes):
    return {'index': index, 'pci': list(pci) if pci else None, 'vendor_id': 0x1002, 'device_id': 0x744C, 'type': 2,
            'name': 'AMD Radeon RX 7900 XT (RADV NAVI31)', 'driver_id': 3, 'driver_version': 0x06800002,
            'driver_info': 'Mesa 26.0.2-arch1.1', **changes}


SOFTWARE = {'pci': None, 'vendor_id': 0x10005, 'device_id': 0, 'type': 4, 'name': 'llvmpipe'}


def line(*devices, **changes):
    return (json.dumps({'schema': 1, 'devices': list(devices), 'bundled': [], **changes}) + '\n').encode()


def error(**fields):
    return (json.dumps({'schema': 1, 'error': 'call', 'call': '', 'result': 0, 'text': '', 'bundled': [], **fields})
            + '\n').encode()


class TestAnswer:

    def test_a_good_answer_keeps_order_and_addresses(self):
        """UL-CARD-2: two identical cards and a software device without an address."""
        found = vulkan_map.parse(line(record(0), record(1, (0, 3, 0, 0)), record(2, **SOFTWARE)))
        assert not found.problem and [device.key for device in found.devices] == [RIGHT, LEFT, None]
        assert found.devices[1] == vulkan_map.VulkanDevice(
            1, LEFT, 0x1002, 0x744C, 2, 'AMD Radeon RX 7900 XT (RADV NAVI31)', 3, 0x06800002, 'Mesa 26.0.2-arch1.1')

    @pytest.mark.parametrize('data', [
        b'', b'rubbish', b'\xff\xfe', b'[]', b'[' * 60000, line(record())[:-9], line(record(), schema=2),
        line(record(), bundled=['x' * 101]), line(record(), bundled=None),
        line(*[record(n) for n in range(65)]), line(record(1)), line('text'),
        line(record(index=True)), line(record(vendor_id='4098')), line(record(device_id=2 ** 32)),
        line(record(driver_version=-1)), line(record(driver_version=1.0)), line(record(name=None)),
        line(record(driver_info='x' * 257)), line(record(pci=(0, 256, 0, 0))), line(record(pci=(0, 3, 0))),
        line({key: value for key, value in record().items() if key != 'pci'}),
    ], ids=lambda data: ascii(data[-60:]))
    def test_a_field_of_the_wrong_type_or_range_spoils_the_whole_answer(self, data):
        """UL-CARD-3: a driver's text is not trusted, and half a list has wrong numbers."""
        assert vulkan_map.parse(data) == vulkan_map.VulkanMap(problem=NOT_READABLE)

    @pytest.mark.parametrize('data, problem', [
        (line(), NO_DRIVER), (error(error='no_library'), NO_LIBRARY),
        (error(call='vkCreateInstance', result=-9), NO_DRIVER),
        (error(call='vkCreateInstance', result=-3), 'Vulkan could not list the graphics devices (error -3)'),
        (error(error='something\x1b[31m', text='x' * 9000), vulkan_map.FAILED),
    ], ids=['none', 'no library', 'no driver', 'an error', 'unknown'])
    def test_the_reason_is_in_plain_words_and_never_the_drivers(self, data, problem):
        """UL-CARD-3: the worker page shows it."""
        assert vulkan_map.parse(data).problem == problem

    def test_names_are_made_safe_to_show(self):
        """UL-CARD-3: a device name goes into logs and alerts."""
        found = vulkan_map.parse(line(record(name='Card\n[2026] LogX: \x1b[31mred')))
        assert found.devices[0].name == 'Card [2026] LogX: [31mred'


class TestFind:

    def test_the_number_is_the_place_in_the_list_not_the_pci_order(self):
        """UL-CARD-3: the lower address comes last here."""
        found = vulkan_map.parse(line(record(0), record(1, **SOFTWARE), record(2, (0, 3, 0, 0))))
        assert vulkan_map.find(found, LEFT)[0].index == 2 and vulkan_map.find(found, RIGHT)[0].index == 0

    @pytest.mark.parametrize('devices, words', [
        ((record(0),), 'does not list Card (pci:0000:03:00.0)'),
        ((record(0, (0, 3, 0, 0)), record(1, (0, 3, 0, 0), driver_info='AMD open 2.0')),
         '2 times (drivers: Mesa 26.0.2-arch1.1, AMD open 2.0)'),
        ((record(0, None),), 'has no PCI address'),   # the right model is not enough
    ])
    def test_none_two_or_no_address_is_no_answer(self, devices, words):
        """UL-CARD-3: never a guess."""
        entry, reason = vulkan_map.find(vulkan_map.parse(line(*devices)), LEFT, 'Card')
        assert entry is None and words in reason

    def test_shared_libraries_word_the_reason_and_refuse_nothing(self):
        """UL-CARD-3: a bundled libz may be harmless, so the card counts when it is listed."""
        found = vulkan_map.parse(line(record(0), bundled=['libz.so.1']))
        assert vulkan_map.find(found, RIGHT)[0].index == 0
        assert 'libz.so.1' in vulkan_map.find(found, LEFT)[1]

    def test_the_problem_of_the_list_is_the_reason(self):
        """UL-CARD-3: no list, no card."""
        assert vulkan_map.find(vulkan_map.VulkanMap(problem=NO_LIBRARY), LEFT) == (None, NO_LIBRARY)


class _Child:
    """A process whose pipe holds ``data``; without ``ends`` it stays, and ``killable`` says if a kill helps."""

    def __init__(self, data=b'', code=0, ends=True, killable=True):
        read, self.write_end = os.pipe()
        self.stdout = os.fdopen(read, 'rb', buffering=0)
        self.returncode, self._code, self._ended, self._killable = None, code, ends, killable
        self.killed, self.args, self.kwargs = False, None, None
        os.write(self.write_end, data)
        if ends:
            self.close()

    def close(self):
        if self.write_end is not None:
            os.close(self.write_end)
            self.write_end = None

    def start(self, args, **kwargs):
        self.args, self.kwargs = args, kwargs
        return self

    def kill(self):
        self.killed = True
        if self._killable:
            self._ended = True
            self.close()

    def wait(self, timeout):
        if not self._ended:
            raise subprocess.TimeoutExpired('child', timeout)
        self.returncode = self._code
        return self._code


@pytest.fixture
def child(monkeypatch):
    monkeypatch.setattr(vulkan_map, '_left', [])
    monkeypatch.setattr(vulkan_map, '_said', {})
    made = []

    def build(**kwargs):
        made.append(_Child(**kwargs))
        return made[-1]
    yield build
    for process in made:
        process.close()


def _late():
    """A clock that is past the limit at its second reading."""
    times = iter((0.0,))
    return lambda: next(times, 1000.0)


class TestChild:

    def test_it_gets_exactly_the_environment_of_the_start(self, child):
        """UL-CARD-2: another environment can give another order."""
        process, env = child(data=line(record(0))), {'HOME': '/p/home', 'NODEVICE_SELECT': '1'}
        assert vulkan_map.make(env, '/p', popen=process.start).devices[0].key == RIGHT
        assert process.kwargs['env'] == env and process.kwargs['cwd'] == '/p' and process.args == vulkan_map.map_command()
        assert process.kwargs['start_new_session'] is True   # a Ctrl+C for the worker does not end it (#754)

    def test_a_driver_that_hangs_is_ended_at_the_limit(self, child):
        """UL-CARD-2: 10 s."""
        process = child(ends=False)
        found = vulkan_map.make({}, '.', popen=process.start, clock=_late())
        assert process.killed and not found.stuck and 'within 10 s' in found.problem

    def test_an_answer_without_an_end_is_cut_while_it_is_read(self, child, tmp_path):
        """UL-CARD-2: 64 KB; a layer that prints for ever fills no memory."""
        flood = tmp_path / 'flood'
        flood.write_bytes(line(record(0)) + b' ' * 200_000)
        process = child(ends=False)
        process.stdout.close()
        with open(flood, 'rb', buffering=0) as process.stdout:
            found = vulkan_map.make({}, '.', popen=process.start)
        assert process.killed and found == vulkan_map.VulkanMap(problem=NOT_READABLE)

    def test_a_child_that_cannot_be_ended_is_left(self, child):
        """UL-PROC-3: one stuck in the driver never holds the worker."""
        process = child(ends=False, killable=False)
        found = vulkan_map.make({}, '.', popen=process.start, clock=_late())
        assert found.stuck and found.problem and vulkan_map._left == [process]

    @pytest.mark.parametrize('code, words', [(-11, 'SIGSEGV'), (3, 'code 3')])
    def test_a_crash_is_a_problem_also_after_a_good_line(self, child, code, words):
        """UL-CARD-3: a driver that crashes here would crash Unreal too."""
        process = child(data=line(record(0)), code=code)
        found = vulkan_map.make({}, '.', popen=process.start)
        assert words in found.problem and not found.devices

    def test_without_a_thread_to_read_it_the_child_is_ended(self, child, monkeypatch):
        """UL-CARD-2: never an exception, and never a child left running."""
        def refuse(_thread):
            raise RuntimeError("can't start new thread")
        process = child(ends=False)
        monkeypatch.setattr(vulkan_map.threading.Thread, 'start', refuse)
        assert vulkan_map.make({}, '.', popen=process.start) == vulkan_map.VulkanMap(problem=vulkan_map.FAILED)
        assert process.killed and process.returncode is not None and process.stdout.closed

    def test_the_child_ends_with_the_worker(self, child, monkeypatch):
        """#610: it is started as every program that must not outlive the worker."""
        started = child(data=line(record(0)))
        monkeypatch.setattr(vulkan_map.blender_process.subprocess, 'Popen', started.start)
        confined = []
        monkeypatch.setattr(vulkan_map.blender_process, 'PLATFORM', 'win32')
        monkeypatch.setattr(vulkan_map.blender_process, '_confine_windows', confined.append)
        monkeypatch.setattr(vulkan_map.blender_process.child_guard, 'add', lambda process: None)
        assert vulkan_map.make({}, '.').devices and confined == [started]

    def test_the_same_problem_is_a_warning_once(self, child, caplog):
        """UL-CARD-3: the list is asked for every minute while a card is missing."""
        def warnings(data):
            caplog.clear()
            vulkan_map.make({}, '.', popen=child(data=data).start)
            return [entry.getMessage() for entry in caplog.records if entry.levelname == 'WARNING']
        no_library, good = error(error='no_library'), line(record(0))
        assert warnings(no_library) and not warnings(no_library)
        assert any(NO_DRIVER in text for text in warnings(line()))
        assert not warnings(good) and warnings(no_library)

    def test_a_program_that_cannot_be_started_is_a_problem(self):
        """UL-CARD-3: never an exception in the job thread."""
        def refuse(*_args, **_kwargs):
            raise RuntimeError('cannot be tied to the worker')
        assert vulkan_map.make({}, '.', popen=refuse).problem == vulkan_map.FAILED

    def test_a_packaged_worker_runs_itself_with_the_reserved_argument(self, monkeypatch):
        """UL-CARD-2: from source the child is a file run without the worker's folders."""
        import run_worker
        assert vulkan_map.map_command()[:2] == [sys.executable, '-I']
        monkeypatch.setattr(sys, 'frozen', True, raising=False)
        assert vulkan_map.map_command() == [sys.executable, run_worker.VULKAN_MAP_ARG]

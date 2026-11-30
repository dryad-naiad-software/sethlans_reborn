# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for the ffmpeg stall watchdog and the running-process set
(video-output spec VO-ENC-4, VO-ENC-5, VO-ENC-9; spec tests 11 and 14).

An injected clock and a fake process stand in for time and ffmpeg; no test
sleeps.  A fake process that must be killed waits on an event (bounded),
which the watchdog's kill sets.
"""

import threading

import pytest

from workers import video_ffmpeg, video_ffmpeg_run
from workers.video_ffmpeg import (
    STALL_MESSAGE, FFmpegStopped, build_concat_command, build_ffmpeg_command, build_mux_command, build_probe_command,
    build_sequence_video_command, run_ffmpeg_output,
)
from workers.video_ffmpeg_run import Watchdog

H264 = {'codec': 'libx264', 'container': 'mp4', 'crf': 23, 'framerate': 24}


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class FakeProc:
    """Yields ``lines``, advancing ``clock`` by ``step`` before each; then ``after`` more seconds.

    With ``hang`` it then waits until killed (at most 5 s), like a stuck ffmpeg.
    """

    def __init__(self, clock, lines, step=0.0, after=0.0, hang=False, kill_code=-9):
        self.clock, self.step, self.after, self.hang, self.kill_code = clock, step, after, hang, kill_code
        self.killed = threading.Event()
        self.returncode = 0
        self.stdout = self._lines(lines)

    def _lines(self, lines):
        for line in lines:
            self.clock.now += self.step
            yield line
        self.clock.now += self.after
        if self.hang:
            self.killed.wait(5)

    def kill(self):
        if self.kill_code is not None:
            self.returncode = self.kill_code
        self.killed.set()

    def wait(self):
        return self.returncode

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    """The watchdog looks at the (fake) clock every millisecond (the conftest gives a fresh process set)."""
    monkeypatch.setattr(video_ffmpeg_run, 'POLL_SECONDS', 0.001)
    monkeypatch.setattr(video_ffmpeg, 'resolve_ffmpeg_executable', lambda: 'ffmpeg')


def _run(cmd, proc, clock, on_line=None):
    return run_ffmpeg_output(cmd, 'test', on_line=on_line, clock=clock, popen=lambda *_a, **_k: proc)


def _encode():
    return build_ffmpeg_command('frame_%06d.png', 'out.mp4', H264)


class TestWatchdog:
    """VO-ENC-4 at the level of one watchdog, driven by hand (no thread)."""

    def test_vo_enc_4_a_growing_frame_keeps_an_encode_alive(self):
        clock, proc = Clock(), FakeProc(Clock(), [])
        dog = Watchdog(proc, encode=True, clock=clock)
        for frame in range(1, 14):  # 13 x 300 s = 3,900 s, past the old one-hour limit
            clock.now += 300
            dog.note(f'frame={frame}\n')
            assert not dog.check()
        assert not proc.killed.is_set() and clock.now > 3600

    def test_vo_enc_4_an_encode_without_a_new_frame_for_600_s_is_killed(self):
        clock, proc = Clock(), FakeProc(Clock(), [])
        dog = Watchdog(proc, encode=True, clock=clock)
        dog.note('frame=5\n')
        for line in ('progress=continue\n', 'frame=5\n', 'fps=0.0\n'):
            clock.now += 200
            dog.note(line)  # none of these is a new frame
        assert dog.check() and dog.killed_by_watchdog and proc.killed.is_set()

    def test_vo_enc_4_a_probe_counts_every_line_and_dies_after_600_s_of_silence(self):
        clock, proc = Clock(), FakeProc(Clock(), [])
        dog = Watchdog(proc, encode=False, clock=clock)
        clock.now += 599
        dog.note('0, 0, 0, 1001, 728, 0x9861f9c1\n')
        clock.now += 599
        assert not dog.check()
        clock.now += 1
        assert dog.check() and proc.killed.is_set()


class TestRunner:
    """VO-ENC-4 through ``run_ffmpeg_output`` with its watchdog thread."""

    def test_vo_enc_4_an_encode_past_an_hour_with_progress_ends_normally(self):
        clock = Clock()
        proc = FakeProc(clock, [f'frame={n}\n' for n in range(1, 14)], step=300)
        assert _run(_encode(), proc, clock) == (0, '')
        assert not proc.killed.is_set() and clock.now > 3600

    def test_vo_enc_4_a_stalled_encode_is_killed_and_reported(self):
        clock = Clock()
        proc = FakeProc(clock, ['frame=1\n', 'progress=continue\n'], after=600, hang=True)
        assert _run(_encode(), proc, clock) == (None, STALL_MESSAGE)
        assert proc.killed.is_set() and STALL_MESSAGE == "FFmpeg made no progress for 10 minutes."

    def test_vo_enc_4_a_run_that_ended_cleanly_as_the_watchdog_fired_is_no_stall(self):
        """Concurrency review: the stall is reported only when the run did not exit 0."""
        clock = Clock()
        proc = FakeProc(clock, ['frame=1\n'], after=600, hang=True, kill_code=None)
        assert _run(_encode(), proc, clock) == (0, '') and proc.killed.is_set()

    def test_vo_enc_4_a_silent_probe_is_killed(self):
        clock, lines = Clock(), []
        proc = FakeProc(clock, ['#tb 0: 1/24000\n'], after=600, hang=True)
        assert _run(build_probe_command('v.mp4'), proc, clock, on_line=lines.append) == (None, STALL_MESSAGE)
        assert lines == ['#tb 0: 1/24000\n']

    def test_vo_enc_4_the_watchdog_is_joined_and_ffmpeg_killed_when_the_reader_raises(self, monkeypatch):
        dogs = []

        class Recorded(Watchdog):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                dogs.append(self)
        monkeypatch.setattr(video_ffmpeg_run, 'Watchdog', Recorded)
        clock = Clock()
        proc = FakeProc(clock, ['0, 0, 0, 1001, 9, 0x1\n'])

        def broken(_line):
            raise RuntimeError('parse')
        with pytest.raises(RuntimeError):
            _run(build_probe_command('v.mp4'), proc, clock, on_line=broken)
        assert proc.killed.is_set() and len(dogs) == 1 and not dogs[0]._thread.is_alive()
        assert not video_ffmpeg_run._PROCESSES._running

    def test_vo_enc_4_progress_on_every_encode_concat_and_mux_never_on_the_probe(self):
        progress = ['-nostdin', '-progress', 'pipe:1', '-nostats']
        commands = [_encode(), build_sequence_video_command('%07d.png', 'o.mp4', H264, (24, 1), 1, 3),
                    build_concat_command('/l.txt', 'o.mp4', 'mp4', (24, 1)),
                    build_mux_command('v.mp4', 's.wav', 'o.mp4', 'mp4', (24, 1))]
        for cmd in commands:
            start = cmd.index('-nostdin')
            assert cmd[start:start + 4] == progress and start < cmd.index('-i')
        assert '-progress' not in build_probe_command('v.mp4')
        assert not hasattr(video_ffmpeg, 'FFMPEG_TIMEOUT_SECONDS')


class TestSequenceBuildRuns:

    def test_vo_enc_5_a_sequence_run_longer_than_an_hour_with_progress_is_not_ended(self):
        from workers import video_sequence_build
        assert not hasattr(video_sequence_build, 'BUILD_SECONDS') and not hasattr(video_sequence_build, 'TOO_LONG')
        clock = Clock()
        cmd = build_sequence_video_command('%07d.png', 'o.mp4', H264, (24000, 1001), 1, 13)
        proc = FakeProc(clock, [f'frame={n}\n' for n in range(1, 14)], step=300)
        assert _run(cmd, proc, clock) == (0, '') and not proc.killed.is_set()


class TestStopAll:
    """VO-ENC-9: every running ffmpeg is known and killed at manager shutdown."""

    def test_vo_enc_9_stop_all_kills_a_registered_process_and_any_later_one(self):
        processes = video_ffmpeg_run._PROCESSES
        running, later = FakeProc(Clock(), []), FakeProc(Clock(), [])
        processes.add(running)
        assert video_ffmpeg.stop_all() == 1 and running.killed.is_set()
        processes.add(later)
        assert later.killed.is_set()

    def test_vo_enc_9_a_run_killed_by_stop_all_raises_ffmpeg_stopped(self):
        """Concurrency review B1: a shutdown kill is no exit code (no build failure is recorded)."""
        clock = Clock()
        proc = FakeProc(clock, ['frame=1\n', 'frame=2\n'])
        with pytest.raises(FFmpegStopped):
            _run(_encode(), proc, clock, on_line=lambda _l: video_ffmpeg.stop_all())
        assert proc.killed.is_set() and video_ffmpeg.stopping()
        later = FakeProc(clock, [])
        with pytest.raises(FFmpegStopped):
            _run(_encode(), later, clock)
        assert later.killed.is_set()

    def test_vo_enc_9_a_reader_failing_on_a_line_cut_short_by_the_stop_raises_ffmpeg_stopped(self):
        """Concurrency re-check: e.g. FrameProbe.line on a truncated '#tb 0:' line during shutdown is no ERROR."""
        clock = Clock()
        proc = FakeProc(clock, ['#tb 0:'])

        def truncated(_line):
            video_ffmpeg.stop_all()
            raise ValueError('invalid literal for int()')
        with pytest.raises(FFmpegStopped) as caught:
            _run(build_probe_command('v.mp4'), proc, clock, on_line=truncated)
        assert isinstance(caught.value.__cause__, ValueError) and proc.killed.is_set()

    def test_vo_enc_9_a_failing_watchdog_still_kills_and_forgets_ffmpeg(self, monkeypatch):
        def broken(*_args, **_kwargs):
            raise RuntimeError('no thread')
        monkeypatch.setattr(video_ffmpeg_run, 'Watchdog', broken)
        proc = FakeProc(Clock(), [])
        with pytest.raises(RuntimeError):
            _run(_encode(), proc, Clock())
        assert proc.killed.is_set() and not video_ffmpeg_run._PROCESSES._running

    def test_vo_enc_9_a_run_is_registered_while_it_reads_and_removed_after(self):
        clock, seen = Clock(), []
        proc = FakeProc(clock, ['frame=1\n'])
        _run(_encode(), proc, clock, on_line=lambda _l: seen.append(proc in video_ffmpeg_run._PROCESSES._running))
        assert seen == [True] and not video_ffmpeg_run._PROCESSES._running

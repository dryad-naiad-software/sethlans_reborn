# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The ffmpeg runner of every video build (video-output spec VO-ENC-4,
VO-ENC-9), split from :mod:`workers.video_ffmpeg`, which re-exports it.

No wall-clock limit: a run may take as long as it needs while it makes
progress.  One :class:`Watchdog` thread per run kills ffmpeg when progress
has stopped for :data:`STALL_SECONDS`:

* a command with ``-progress pipe:1`` (encode, concat, mux) makes progress
  when a ``frame=<n>`` line on stdout carries a higher ``n`` than before;
* any other command (the ``framecrc`` probe, whose stdout is the packet
  list) makes progress with each new stdout line.

FFmpeg 9.0.2 (probed 2026-11-30) writes ``frame=`` lines with
``-progress pipe:1`` for an encode, a concat by stream copy and a mux by
stream copy, every ``-stats_period`` (0.5 s by default) and once at the
end.

A run killed by its watchdog (and not ended cleanly) reports
:data:`STALL_MESSAGE`.  Every running ffmpeg is kept in a lock-protected
set from before its first read until it has ended; :func:`stop_all` (the
manager's shutdown) kills them, and a run that starts afterwards is killed
at once.  A run that ends while the manager is stopping raises
:class:`FFmpegStopped` instead of returning an exit code: the caller must
not record it as a failed build (an interrupted build is reset at the next
start).  :func:`stopping` tells a caller not to start new work.  The clock
is injectable, so tests need no sleep.
"""

import logging
import os
import subprocess
import tempfile
import threading
import time

from shared.outside_env import outside_env

logger = logging.getLogger(__name__)

# Progress must not stop for longer than this (VO-ENC-4).
STALL_SECONDS = 600
STALL_MESSAGE = "FFmpeg made no progress for 10 minutes."
# How often the watchdog looks at the clock.
POLL_SECONDS = 5.0
# At most this much of ffmpeg's stderr is kept (the end of it); the rest is discarded.
STDERR_TAIL_BYTES = 64 * 1024


class FFmpegStopped(Exception):
    """The run ended because the manager is stopping; not a build failure."""


def _kill(proc):
    try:
        proc.kill()
    except OSError:  # it ended meanwhile
        pass


class _Processes:
    """The running ffmpeg processes; ``stop_all`` kills them and every later one."""

    def __init__(self):
        self._lock = threading.Lock()
        self._running = set()
        self._stopped = False

    def add(self, proc):
        with self._lock:
            self._running.add(proc)
            stopped = self._stopped
        if stopped:
            logger.info("The manager is stopping; ending the ffmpeg run that just started.")
            _kill(proc)

    def stopping(self):
        with self._lock:
            return self._stopped

    def discard(self, proc):
        with self._lock:
            self._running.discard(proc)

    def stop_all(self):
        with self._lock:
            self._stopped = True
            running = list(self._running)
        for proc in running:
            _kill(proc)
        if running:
            logger.info("Stopped %d ffmpeg run(s) at manager shutdown.", len(running))
        return len(running)


_PROCESSES = _Processes()


def stop_all():
    """Kill every running ffmpeg, and any that starts later (VO-ENC-9); returns how many were running."""
    return _PROCESSES.stop_all()


def stopping():
    """Whether :func:`stop_all` has run: start no new build."""
    return _PROCESSES.stopping()


class Watchdog:
    """Kills ``proc`` when it has made no progress for ``stall`` seconds of ``clock``.

    ``encode``: progress is a growing ``frame=`` value (``-progress``
    output); otherwise every stdout line counts.
    """

    def __init__(self, proc, encode, clock=time.monotonic, stall=None, poll=None):
        self.proc, self.encode, self.clock = proc, encode, clock
        self.stall = STALL_SECONDS if stall is None else stall
        self.poll = POLL_SECONDS if poll is None else poll
        self.killed_by_watchdog = False
        self._lock = threading.Lock()
        self._last = clock()
        self._frame = -1
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name='ffmpeg-watchdog', daemon=True)

    def note(self, line):
        """Feed one stdout line."""
        if self.encode:
            key, _, value = line.strip().partition('=')
            if key != 'frame':
                return
            try:
                frame = int(value)
            except ValueError:
                return
            with self._lock:
                if frame > self._frame:
                    self._frame, self._last = frame, self.clock()
            return
        with self._lock:
            self._last = self.clock()

    def check(self):
        """Kill the process when progress has stopped too long; returns whether it did."""
        with self._lock:
            stalled = self.clock() - self._last >= self.stall
            if stalled:
                self.killed_by_watchdog = True
        if stalled:
            logger.warning("FFmpeg made no progress for %s s; killing it.", self.stall)
            _kill(self.proc)
        return stalled

    def _run(self):
        try:
            while not self._stop.wait(self.poll):
                if self.check():
                    return
        except Exception:  # noqa: BLE001 -- a watchdog failure must not crash the thread
            logger.exception("The ffmpeg watchdog failed.")

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join()


def _tail(handle):
    size = handle.seek(0, os.SEEK_END)
    handle.seek(max(0, size - STDERR_TAIL_BYTES))
    return handle.read().decode('utf-8', 'replace')


def _read(proc, watchdog, on_line):
    for line in proc.stdout:
        watchdog.note(line)
        if on_line is not None:
            on_line(line)
    return proc.wait()


def run_ffmpeg_output(cmd, subject, on_line=None, clock=time.monotonic, popen=subprocess.Popen):
    """Run ffmpeg; return ``(returncode, the last 64 KiB of stderr)``, ``(None, STALL_MESSAGE)`` when stalled.

    Each stdout line goes to ``on_line`` as it comes (and to the watchdog).
    stderr goes to a temporary file, so a chatty run never fills memory.

    Raises:
        FFmpegStopped: the run ended while the manager is stopping.
    """
    logger.info("Running ffmpeg for %s: %s", subject, ' '.join(cmd))
    with tempfile.TemporaryFile() as err:
        with popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
                   text=True, errors='replace', shell=False, env=outside_env()) as proc:
            _PROCESSES.add(proc)
            watchdog = None
            try:
                watchdog = Watchdog(proc, '-progress' in cmd, clock)
                watchdog.start()
                code = _read(proc, watchdog, on_line)
            except BaseException as exc:
                _kill(proc)
                if _PROCESSES.stopping():
                    # A reader failing on a line the shutdown kill cut short is no build failure.
                    raise FFmpegStopped(f"FFmpeg for {subject} was stopped with the manager.") from exc
                raise
            finally:
                if watchdog is not None:
                    watchdog.stop()
                _PROCESSES.discard(proc)
        if _PROCESSES.stopping():
            raise FFmpegStopped(f"FFmpeg for {subject} was stopped with the manager.")
        if watchdog.killed_by_watchdog and code != 0:
            return None, STALL_MESSAGE
        return code, _tail(err)


def failure_text(subject, code, stderr):
    """Log a failed run's stderr; return the text for the record.

    stderr quotes the manager's paths, so it goes to the log only (UR-OW-7).
    """
    logger.error("FFmpeg failed for %s (exit %d): %s", subject, code, stderr)
    return f"FFmpeg failed (exit {code}); see the manager log."


def run_ffmpeg(cmd, subject):
    """
    Run ffmpeg and return (success, error_message) tuple.

    ``subject`` names what is being built in the log lines, e.g.
    ``'animation 7'``. Returns (True, None) on success, (False,
    error_msg) on failure.
    """
    code, stderr = run_ffmpeg_output(cmd, subject)
    if code is None:
        return False, stderr
    if code != 0:
        return False, failure_text(subject, code, stderr)
    return True, None

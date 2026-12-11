# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The child's status file and the context an action gets (UP-SND-2, UP-SND-3).

- ``StatusWriter``: ``<work folder>/status.json`` written through a temporary file and ``os.replace``;
  ``update`` is rate-limited (progress, at most every 0.2 s), ``update(immediate=True)`` writes now with
  ``attempts`` tries (a stage change: one), ``final`` is always made (retried for up to 10 s).  A result that
  cannot be serialised becomes ``{seq, state: "failed", error}``.
- ``Context``: stage and progress, findings, the cancel event and abort hooks, the secrets that are kept out of
  error texts, the partial results (``result``) and ``committed``, which flags a create the manager may answer
  after a cancel with ``"committing": true`` and writes its end together with the result so far.
"""

import json
import os
import threading
import time

from . import errors

WRITE_INTERVAL = 0.2
STATUS_NAME = "status.json"
PAUSE_TEXT = "Cancelling after the manager answers…"
UNWRITABLE_TEXT = "The result could not be written."
FINAL_ATTEMPTS = 1000  # 10 ms apart: the final write is retried for up to 10 s
PARTIAL_ATTEMPTS = 20
_RETRY = threading.Event()  # never set: ``wait`` is a short pause while a reader holds the file (Windows)


def finding_rows(findings):
    """``[level, code, text, items, more]`` per finding."""
    return [[each.level, each.code, each.text, list(each.items), each.more] for each in findings]


class StatusWriter:
    """Writes the status file atomically.  ``update`` is rate-limited (progress); ``update(immediate=True)`` writes
    now with ``attempts`` tries (a stage change: one); ``final`` is always made."""

    def __init__(self, work, clock=time.monotonic):
        self._path = os.path.join(work, STATUS_NAME)
        self._tmp = self._path + ".tmp"
        self._clock = clock
        self._lock = threading.Lock()
        self._last = None
        self.status = {'seq': 0, 'state': 'running', 'stage': 'starting', 'text': "", 'done_bytes': 0,
                       'total_bytes': 0, 'findings': [], 'result': None, 'error': "", 'partial_path': "",
                       'committing': False}

    def update(self, immediate=False, attempts=1, **fields):
        """Set fields; written now when ``immediate`` or the last write is 0.2 s old, else with a later write."""
        with self._lock:
            self.status.update(fields)
            now = self._clock()
            if immediate or self._last is None or now - self._last >= WRITE_INTERVAL:
                self._write(attempts)
                self._last = now

    def final(self, state, **fields):
        """The final write: always made (a reader holding the file only delays it)."""
        self.update(immediate=True, attempts=FINAL_ATTEMPTS, state=state, **fields)

    def _payload(self, seq):
        try:
            return json.dumps(dict(self.status, seq=seq)).encode('utf-8')
        except (TypeError, ValueError, RecursionError):  # a result that cannot be serialised: a minimal failure
            return json.dumps({'seq': seq, 'state': "failed", 'error': UNWRITABLE_TEXT}).encode('utf-8')

    def _write(self, attempts):
        seq = self.status['seq'] + 1
        with open(self._tmp, 'wb') as handle:
            handle.write(self._payload(seq))
        for _attempt in range(attempts):
            try:
                os.replace(self._tmp, self._path)
            except PermissionError:  # Windows: a reader has the file open for a moment
                _RETRY.wait(0.01)
                continue
            self.status['seq'] = seq
            return True
        return False


class Context:
    """What an action gets: stage and progress, findings, cancel, abort hooks, secrets and the partial results."""

    def __init__(self, writer, project_dir, store_folder):
        self.writer = writer
        self.project_dir = project_dir
        self.store_folder = store_folder
        self.cancel_event = threading.Event()
        self.secrets = []
        self.result = {}
        self.forget_token_on_401 = True
        self._aborts = []
        self._lock = threading.Lock()

    def stage(self, stage, text):
        self.writer.update(immediate=True, stage=stage, text=text)  # a stage change is written at once (one try)

    def progress(self, stage, text, done, total):
        self.writer.update(stage=stage, text=text, done_bytes=done, total_bytes=total)

    def set_findings(self, findings):
        self.writer.update(findings=finding_rows(findings))

    def set_partial(self, path):
        """The ``.part`` file being written: written at once, so the editor can delete it if this process is killed."""
        self.writer.update(immediate=True, attempts=PARTIAL_ATTEMPTS, partial_path=path)

    def committed(self, func):
        """``func`` wrapped so the status says ``committing`` while it runs (a create that cannot be aborted)."""
        def run(*args, **kwargs):
            self.check_cancel()  # a retry after a cancel is not sent
            self.writer.update(immediate=True, attempts=PARTIAL_ATTEMPTS, committing=True)
            try:
                return func(*args, **kwargs)
            finally:  # the end of a commit carries what has been made so far
                self.writer.update(immediate=True, attempts=PARTIAL_ATTEMPTS, committing=False,
                                   result=dict(self.result))
        return run

    def check_cancel(self):
        if self.cancel_event.is_set():
            raise errors.Cancelled()

    def add_abort(self, hook):
        """Run ``hook()`` (from the cancelling thread) when the task is cancelled."""
        with self._lock:
            self._aborts.append(hook)
        if self.cancel_event.is_set():
            hook()

    def remove_abort(self, hook):
        with self._lock:
            if hook in self._aborts:
                self._aborts.remove(hook)

    def cancel(self):
        self.cancel_event.set()
        if self.writer.status.get('committing'):
            self.writer.update(immediate=True, attempts=PARTIAL_ATTEMPTS, text=PAUSE_TEXT)
        with self._lock:
            hooks = list(self._aborts)
        for hook in hooks:
            try:
                hook()
            except Exception:  # an abort hook must never stop the cancel
                pass

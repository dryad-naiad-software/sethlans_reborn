# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The add-on's module memory (BA-UI-2, BA-UP-2, BA-NET-5).

Everything the panel shows that is not a scene setting lives here, never in
a ``bpy`` property: the one task slot, the running task's stage, progress,
findings and result, the pairing in progress (address, code, fingerprint),
the manager's project list, and the panel's field values (``form``; the
``WindowManager`` properties read and write them through ``get``/``set``, so
a field left empty shows the scene's default).

``STATE.drain()`` applies the running task's messages (``apply``), called
from the timer on the main thread.  Nothing here imports ``bpy``.
"""

import textwrap

from ..core import send, store
from ..core.errors import StoreRefused
from ..core.facts import ERROR, PROJECT_EXISTING
from ..core.payloads import FORMAT_EXTENSIONS, file_stem
from ..core.task import FINAL_KINDS, TaskSlot

NO_PROJECT = 'NONE'
NO_PROJECT_ITEM = (NO_PROJECT, "Choose a project", "Refresh the list to see the manager's projects", 0)
DEVICES = ('CPU', 'GPU', 'ANY')
DISCONNECTED_TEXT = "Disconnected from the manager."
OFFLINE_DISCONNECT_TEXT = (
    "Online access is off, so only this computer forgot the connection; its token is still valid. "
    "Revoke '{name}' on the Connect Blender page."
)
# The panel's frame fields; From scene clears them, so they show the scene's values again.
FRAME_KEYS = ('frame', 'frame_start', 'frame_end', 'frame_step')


class Pairing:
    """A pairing in progress: kept in module memory only, cleared on every outcome (BA-NET-5)."""

    __slots__ = ('address', 'code', 'fingerprint')

    def __init__(self, address, code):
        self.address, self.code, self.fingerprint = address, code, None


def default_device(engine, cycles_device):
    """The scene's Cycles device (``CPU`` or ``GPU``); ``ANY`` for other engines (BA-UI-4)."""
    return cycles_device if engine == 'CYCLES' and cycles_device in ('CPU', 'GPU') else 'ANY'


def default_format(file_format):
    """The scene's format when the farm renders it, else ``PNG`` (PF-W4 then says so)."""
    return file_format if file_format in FORMAT_EXTENSIONS else 'PNG'


def default_name(blend_path):
    """The ``.blend`` file name without its extension; ``''`` for an unsaved file."""
    return file_stem(blend_path) if blend_path else ''


def wrap(text, width):
    """``text`` as lines of at most ``width`` characters (panel labels do not wrap)."""
    lines = []
    for paragraph in text.splitlines() or ['']:
        lines.extend(textwrap.wrap(paragraph, max(10, width)) or [''])
    return lines


def series_text(series):
    return f"Blender {series[0]}.{series[1]}" if series else "Blender version not known"


class AddonState:
    """The module memory; ``STATE`` is the one instance."""

    def __init__(self):
        self.slot = TaskSlot()
        self.reset()

    def reset(self):
        """Forget everything but the task slot (unregister, after the task stopped)."""
        self.kind = None
        self.active = False
        self.stage = ''
        self.progress = None
        self.findings = []
        self.paused = False
        self.asking = False
        self.result = None
        self.message = ''
        self.message_is_error = False
        self.pairing = None
        self.projects = []
        self.project_items = [NO_PROJECT_ITEM]
        self.manager_addon_version = None
        self.form = {}
        self.store_problem = ''
        self._connection = None
        self._folder = None

    # --- the stored connection --------------------------------------------

    def connection(self, folder):
        """The stored connection (read once, until ``invalidate``); ``store_problem`` says why there is none."""
        if self._folder != folder:
            self._folder = folder
            self._connection, self.store_problem = None, ''
            try:
                self._connection = store.load(folder) if folder else None
            except StoreRefused as exc:
                self.store_problem = exc.text
            except OSError as exc:
                self.store_problem = f"The connection file could not be read: {exc.strerror or exc}"
        return self._connection

    def invalidate(self):
        self._folder = None

    # --- tasks ------------------------------------------------------------

    def start(self, kind, target, *args):
        """Start the one task (``TaskBusy`` while one runs) and forget the last outcome.

        A task that ended before the timer carried its last messages over is
        drained first, so its outcome (a project list, a token loss) is kept.
        """
        if not self.slot.running():
            self.drain()
        task = self.slot.start(kind, target, *args)
        self.kind, self.active = kind, True
        self.stage, self.progress, self.result, self.paused, self.asking = '', None, None, False, False
        self.message, self.message_is_error = '', False
        return task

    def running(self, kind=None):
        """``True`` while a task (of ``kind``, when given) has not ended."""
        return self.active and (kind is None or self.kind == kind)

    def drain(self):
        """Apply the waiting messages; ``True`` once the task's final message was applied (or none runs)."""
        task = self.slot.current
        if task is None or not self.active:
            return True
        for message in task.drain():
            self.apply(message)
        return not self.active

    def apply(self, message):
        """Apply one task message (``core.task``); ``True`` for a final one."""
        kind, payload = message[0], message[1:]
        getattr(self, '_on_' + kind)(*payload)
        if kind in FINAL_KINDS:
            self.active = False
            self.progress = None
            return True
        return False

    def _on_stage(self, text):
        self.stage = text

    def _on_progress(self, done, total):
        self.progress = (done, total)
        self.stage = send.upload_text(done, total)

    def _on_findings(self, findings):
        self.findings = list(findings)
        self.paused = self.kind == 'send' and not any(f.level == ERROR for f in self.findings)

    def _on_projects(self, projects):
        self.set_projects(projects)

    def _on_fingerprint(self, fingerprint):
        if self.pairing is not None:
            self.pairing.fingerprint = fingerprint

    def _on_project(self, project):
        """A send created ``project``: the panel switches to it (BA-UP-1, Partial results)."""
        if all(known['id'] != project['id'] for known in self.projects):
            self.set_projects(self.projects + [project])
        self.form['project_mode'] = PROJECT_EXISTING
        self.form['project_id'] = project['id']

    def _on_done(self, result):
        self.paused = False
        if self.kind == 'send':
            self.result, self.findings = result, []
        elif self.kind == 'redeem':
            self.pairing = None
            self.message = result['text']
            self.manager_addon_version = result['addon_version']
            self.invalidate()
        elif self.kind == 'refresh':
            self.manager_addon_version = result['addon_version']
        elif self.kind == 'disconnect':
            self.message = DISCONNECTED_TEXT
            self._forget_manager()

    def _end(self, text, is_error):
        self.paused = False
        self.message, self.message_is_error = text, is_error
        if self.kind in ('fingerprint', 'redeem'):
            self.pairing = None

    def _on_error(self, text):
        self._end(text, True)
        if self.kind == 'disconnect':  # the store file is deleted whatever the answer
            self._forget_manager()

    def _on_cancelled(self, text):
        self._end(text, False)

    def _on_revoked(self, text):
        self._end(text, True)
        self._forget_manager()

    def _forget_manager(self):
        self.set_projects([])
        self.manager_addon_version = None
        self.invalidate()

    # --- what the panel offers ---------------------------------------------

    def set_projects(self, projects):
        """Keep the list and the enum items built from it (the items callback returns these tuples)."""
        self.projects = list(projects)
        self.project_items = [NO_PROJECT_ITEM] + [
            (p['id'], p['name'], series_text(p['series']), number)
            for number, p in enumerate(self.projects, start=1)
        ]

    def chosen_project(self):
        """The chosen existing project, or ``None`` when none (or one no longer listed) is chosen."""
        wanted = self.form.get('project_id')
        return next((p for p in self.projects if p['id'] == wanted), None)

    def show_findings(self, findings, asking=False):
        """Findings of Check, or of Send before it starts; ``asking``: warnings only, **Send anyway** or **Back**."""
        self.findings, self.asking = list(findings), asking
        self.message, self.message_is_error, self.result = '', False, None

    def clear_outcome(self):
        """**Dismiss** / **Back**: the message, the result and the findings go."""
        if not self.active:
            self.message, self.message_is_error, self.result = '', False, None
            self.findings, self.paused, self.asking = [], False, False

    def cancel_pairing(self):
        self.pairing = None

    def forget_here(self, folder, connection):
        """Disconnect with online access off (BA-NET-7): the store is deleted, no request is made."""
        store.delete(folder)
        name = connection.computer_name if connection is not None and connection.computer_name else "this computer"
        self.kind, self.message, self.message_is_error = 'disconnect', OFFLINE_DISCONNECT_TEXT.format(name=name), True
        self._forget_manager()


STATE = AddonState()

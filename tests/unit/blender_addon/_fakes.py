# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Builders and fakes for the Blender add-on core's unit tests (no Blender, no network).

- ``scene_facts`` / ``send_plan`` / ``stored_connection``: clean values a
  test changes one field of.
- ``FakeManager``: stands in for ``tls_client.open_pinned``; each request
  gets a ``FakeConn`` and an answer by ``(method, path)``. ``hook(conn)``
  runs on every send, so a test can cancel mid-request; ``answer_hook(conn)``
  runs once an answer is read. Each connection's
  ``sock`` is one end of a real ``socket.socketpair()``, published to the
  caller's ``holder`` as the real ``open_pinned`` does, so ``is_cut()``
  shows whether a cancel really shut it down. ``close()`` frees them.
- ``FakePopen``: stands in for ``subprocess.Popen`` in ``pack_child.run_child``;
  its child writes the packed copy and the report on its first ``wait``,
  or, with ``on_wait``, never ends by itself (``wait`` times out).
"""
import json
import os
import socket
import subprocess

import pytest

from blender_addon.sethlans.core import facts, store

URL = "https://192.0.2.10:8080"
FINGERPRINT = "ab" * 32
TOKEN = "sbt_" + "t" * 43
PROJECT_DIR = os.path.abspath(os.path.join(os.sep, "projects", "shot"))
BLEND = os.path.join(PROJECT_DIR, "shot.blend")
COPY_BYTES = b"BLENDER-v405" + bytes(20)
PROJECT_ID = "3f2b8c1e-6d4a-4c1f-9a7e-2b5d8e9f0a11"


def private_folder(path):
    """``path`` made with its parents, mode 0o700 (owner only on POSIX, whatever the umask)."""
    path.mkdir(parents=True)
    os.chmod(path, 0o700)
    return path


def dir_link(link, target):
    """A junction (Windows) or directory symlink at ``link``; skip when this machine can make neither."""
    try:
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
        return
    except (ImportError, OSError):
        pass
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"no junction or directory symlink rights here: {exc}")


def scene_facts(**changes):
    """``SceneFacts`` that pass every pre-flight rule (Cycles, saved, 4.5.17)."""
    values = dict(online_access=True, is_saved=True, is_dirty=False, filepath=BLEND, scene_name="Scene",
                  engine="CYCLES", has_camera=True, file_format="PNG", blender_version=(4, 5, 17))
    values.update(changes)
    return facts.SceneFacts(**values)


def send_plan(**changes):
    """A ``SendPlan`` for an existing 4.5 project, one still frame, that passes every rule."""
    values = dict(project_mode=facts.PROJECT_EXISTING, project_id=PROJECT_ID, project_name="Shot project",
                  project_series=(4, 5), job_name="Shot one", render_mode=facts.RENDER_STILL, frame_start=1,
                  frame_end=1, frame_step=1, render_device="GPU", output_format="PNG", scene_name="Scene",
                  blend_path=BLEND, binary_path="blender-bin", pack_script="pack_script.py",
                  addon_version="1.0.0", manager_addon_version="1.0.0")
    values.update(changes)
    return facts.SendPlan(**values)


def stored_connection(token=TOKEN):
    return store.Connection(URL, FINGERPRINT, token, 7 if token else None, "artist", "studio-pc")


def good_report(**changes):
    """A child report that passes the schema (BA-PK-1)."""
    report = {"blender": "4.5.17", "scene": "Scene", "pack_errors": [], "leftover": [], "refused": [],
              "truncated": False}
    report.update(changes)
    return report


def leftover(path, kind, raw=None, library='', sequence='', tree=False):
    """One leftover of a child report; ``raw`` defaults to a ``//`` path (a stored relative path)."""
    raw = "//" + os.path.basename(str(path)) if raw is None else raw
    return {"path": str(path), "kind": kind, "raw": raw, "library": library, "sequence": sequence, "tree": tree}


class FakeResponse:
    def __init__(self, status, data):
        self.status = status
        self._raw = b"" if data is None else json.dumps(data).encode("utf-8")
        self._headers = {"Content-Type": "application/json", "Content-Length": str(len(self._raw))}

    def getheader(self, name, default=None):
        return self._headers.get(name, default)

    def read(self, amount=-1):
        return self._raw if amount < 0 else self._raw[:amount]

    def close(self):
        pass


class FakeConn:
    """One pinned connection; records the request line, headers and body bytes."""

    def __init__(self, manager):
        self.manager = manager
        self.sock, self.peer = socket.socketpair()
        self.method = self.path = None
        self.headers = {}
        self.body = bytearray()
        self.closed = False
        self.published = False  # handed to the client's SocketHolder, so an abort can cut it

    def request(self, method, path, body=None, headers=None):
        self.method, self.headers = method, dict(headers or {})
        self.path, _, self.query = path.partition('?')
        self.body += body or b""
        self.manager.on_send(self)

    def putrequest(self, method, path, **kwargs):
        self.method, self.path = method, path

    def putheader(self, name, value):
        self.headers[name] = value

    def endheaders(self):
        pass

    def send(self, data):
        self.body += data
        self.manager.on_send(self)

    def getresponse(self):
        cancel = self.manager.cancel_event
        if self.published and cancel is not None and cancel.is_set() and self.is_cut():
            raise OSError("the socket was shut down")
        response = FakeResponse(*self.manager.answers[(self.method, self.path)])
        if self.manager.answer_hook is not None:
            self.manager.answer_hook(self)
        return response

    def close(self):
        self.closed = True  # the real sockets stay open until FakeManager.close(), so is_cut() still tells

    def is_cut(self):
        """``True`` when this end was shut down or closed: the peer reads end-of-file or a reset."""
        self.peer.settimeout(2)
        try:
            return self.peer.recv(1) == b""
        except TimeoutError:
            return False
        except OSError:
            return True

    def json_body(self):
        return json.loads(bytes(self.body).decode("utf-8"))


class FakeManager:
    """Answers ``{(method, path): (status, data)}``; ``conns`` holds every connection opened."""

    def __init__(self, answers):
        self.answers = dict(answers)
        self.conns = []
        self.hook = None
        self.answer_hook = None  # runs once an answer is read, before the client sees it
        self.cancel_event = None  # set by a test that cancels, so getresponse fails on a cut socket

    def open_pinned(self, host, port, fingerprint, holder=None, **kwargs):
        conn = FakeConn(self)
        self.conns.append(conn)
        if holder is not None:
            holder.publish(conn.sock)
            conn.published = True
        return conn

    def close(self):
        for conn in self.conns:
            conn.sock.close()
            conn.peer.close()

    def on_send(self, conn):
        if self.hook is not None:
            self.hook(conn)

    @property
    def calls(self):
        return [(conn.method, conn.path) for conn in self.conns]

    def conn_for(self, path):
        return next(conn for conn in self.conns if conn.path == path)


class FakeChild:
    def __init__(self, popen, argv, kwargs):
        self.popen, self.argv, self.kwargs = popen, argv, kwargs
        self.returncode = None
        self.killed = False
        self.waits = 0

    def wait(self, timeout=None):
        self.waits += 1
        if self.killed:
            return self.returncode
        if self.popen.on_wait is not None:
            self.popen.on_wait(self)
            raise subprocess.TimeoutExpired(self.argv, timeout)
        out_blend, report_path = self.argv[-3], self.argv[-2]
        with open(out_blend, "wb") as handle:
            handle.write(self.popen.copy)
        with open(report_path, "w", encoding="utf-8") as handle:
            json.dump(self.popen.report, handle)
        self.returncode = self.popen.code
        return self.returncode

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9


class FakePopen:
    """``popen`` for ``run_child``; ``procs`` holds every child started."""

    def __init__(self, report=None, copy=COPY_BYTES, code=0, on_wait=None):
        self.report = good_report() if report is None else report
        self.copy, self.code, self.on_wait = copy, code, on_wait
        self.start_error = None  # an OSError the child's start raises (no binary, no rights)
        self.procs = []

    def __call__(self, argv, **kwargs):
        if self.start_error is not None:
            raise self.start_error
        proc = FakeChild(self, argv, kwargs)
        self.procs.append(proc)
        return proc

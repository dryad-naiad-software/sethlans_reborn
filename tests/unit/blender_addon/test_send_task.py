# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The send task in its thread (BA-UP-1, BA-PK-1).

The manager is a ``FakeManager`` behind ``tls_client.open_pinned`` and the
packing child a ``FakePopen`` behind ``pack_child.run_child``; the task's
progress clock is constant, so progress is posted for the first and last
chunk only. Every thread is joined (``tasks`` fixture).
"""
import functools
import io
import os
import re
import types
import zipfile

import pytest

from blender_addon.sethlans.core import pack_child, preflight, send, tls_client
from blender_addon.sethlans.core.facts import PROJECT_NEW
from blender_addon.sethlans.core.task import Task

from ._fakes import (BLEND, COPY_BYTES, PROJECT_DIR, PROJECT_ID, TOKEN, URL, FakeManager, FakePopen, good_report,
                     leftover, scene_facts, send_plan, stored_connection)

PID = PROJECT_ID
NEW = dict(project_mode=PROJECT_NEW, project_id=None, project_series=None)
PROJECT = {"id": PID, "name": "Shot project", "renderer": "BLENDER", "blender_version_details": {"major": 4, "minor": 5}}
CHECK = ('GET', '/api/assets/upload-check/')
CREATE, ASSETS, JOBS = ('POST', '/api/projects/'), ('POST', '/api/assets/'), ('POST', '/api/jobs/')
ANSWERS = {CHECK: (204, None), CREATE: (201, PROJECT), ASSETS: (201, {"id": "a-1"}), JOBS: (201, {"id": "j-1"})}
WAIT = 5
# A leftover outside the project folder: never zipped, so it stays a PF-W6 finding.
OUTSIDE_VDB = os.path.join(os.path.dirname(PROJECT_DIR), "other", "a.vdb")


@pytest.fixture
def env(user_folder, monkeypatch, request, tasks):
    folder = user_folder
    manager, popen = FakeManager(ANSWERS), FakePopen()
    request.addfinalizer(manager.close)
    monkeypatch.setattr(tls_client, 'open_pinned', manager.open_pinned)
    monkeypatch.setattr(pack_child, 'run_child', functools.partial(pack_child.run_child, popen=popen))

    def make(fact_changes=None, **plan_changes):
        plan = send_plan(store_folder=str(folder), **plan_changes)
        task = Task('send', send.run_send, (scene_facts(**(fact_changes or {})), plan, stored_connection()),
                    clock=lambda: 0.0)
        tasks.append(task)
        return task

    return types.SimpleNamespace(folder=folder, manager=manager, popen=popen, make=make)


def _finish(task):
    task.thread.join(WAIT)
    assert not task.is_alive()
    return task.drain()


def _until(task, kind):
    """Messages up to and including the first of ``kind`` (blocking, with a deadline)."""
    found = []
    while not found or found[-1][0] != kind:
        found.append(task.messages.get(timeout=WAIT))
    return found


def _outbox(env):
    return os.listdir(env.folder / "outbox")


class TestSend:
    def test_messages_in_order_on_success(self, env):
        """BA-UP-1: pack, create the project, upload, create the job; one final done; outbox removed.
        BA-PK-1: the child's fixed argv, no shell, output to the log file."""
        task = env.make(**NEW).start()
        msgs = _finish(task)
        assert [m[0] for m in msgs] == ['stage', 'stage', 'project', 'stage', 'progress', 'progress', 'stage', 'done']
        assert msgs[0] == ('stage', "Packing a copy…") and msgs[-2] == ('stage', "Creating the job…")
        assert msgs[2] == ('project', {"id": PID, "name": "Shot project", "series": (4, 5)})
        assert msgs[5][1] == msgs[5][2]
        assert msgs[-1] == ('done', {"kind": "job", "job_id": "j-1", "job_name": "Shot one", "project_id": PID,
                                     "project_name": "Shot project", "url": f"{URL}/projects/{PID}"})
        manager = env.manager
        assert manager.calls == [CHECK, CREATE, ASSETS, JOBS]
        assert manager.conns[0].query == f"size={len(COPY_BYTES)}"
        assert manager.conn_for('/api/projects/').json_body() == {"name": "Shot project", "renderer": "BLENDER"}
        assert manager.conn_for('/api/jobs/').json_body()["asset_id"] == "a-1"
        assert {conn.headers['Authorization'] for conn in manager.conns} == {f"Bearer {TOKEN}"}
        [proc] = env.popen.procs
        assert proc.argv[:11] == ["blender-bin", "--background", "--factory-startup", "--disable-autoexec",
                                  "--offline-mode", BLEND, "--python-exit-code", "3", "--python", "pack_script.py", "--"]
        workdir = os.path.dirname(proc.argv[-3])
        assert os.path.dirname(proc.argv[-2]) == workdir and proc.argv[-1] == str(env.folder)
        assert os.path.dirname(workdir) == str(env.folder / "outbox")
        assert re.fullmatch(r"[0-9a-f]{32}", os.path.basename(workdir))
        assert proc.kwargs['shell'] is False
        assert _outbox(env) == []

    @pytest.mark.parametrize('step, calls, final', [
        ('pack', [], ('cancelled', "Cancelled.")),
        ('upload', [CHECK, ASSETS], ('cancelled', "Cancelled.")),
        ('job', [CHECK, ASSETS], ('cancelled', "Cancelled. The scene was uploaded but the job was not created.")),
    ])
    def test_cancel_stops_the_step_and_cleans_up(self, env, step, calls, final):
        """BA-UP-1 / BA-PK-1: Cancel during pack kills the child; during the upload it cuts the socket; at the job
        step (after the upload's answer) no job is created and the message says the scene was uploaded. The
        outbox is removed every time. (A Cancel after a create request is sent: test_client.py.)"""
        task = env.make()
        env.manager.cancel_event = task.ctx.cancel_event
        if step == 'pack':
            env.popen.on_wait = lambda proc: task.cancel()
        elif step == 'upload':
            env.manager.hook = lambda conn: conn.method == 'POST' and task.cancel()
        else:
            env.manager.answer_hook = lambda conn: conn.method == 'POST' and task.cancel()
        msgs = _finish(task.start())
        assert msgs[-1] == final
        assert env.manager.calls == calls
        if step == 'pack':
            assert env.popen.procs[0].killed
        if step == 'upload':
            assert env.manager.conns[-1].is_cut()
        assert _outbox(env) == []

    @pytest.mark.parametrize('failing, answer, text', [
        (ASSETS, {"detail": "The scene is not a .blend file."}, "The scene is not a .blend file."),
        (JOBS, {"name": ["This field is required."]},
         "The scene was uploaded but the job was not created: name: This field is required."),
    ], ids=['upload-fails', 'job-create-fails'])
    def test_failure_after_project_create_keeps_the_project(self, env, failing, answer, text):
        """BA-UP-1 partial results: the created project is posted (the panel switches to it); a failed job create
        says the scene was uploaded; BA-UP-6 field errors name the field."""
        env.manager.answers[failing] = (400, answer)
        msgs = _finish(env.make(**NEW).start())
        assert ('project', {"id": PID, "name": "Shot project", "series": (4, 5)}) in msgs
        assert msgs[-1] == ('error', text)
        assert _outbox(env) == []

    @pytest.mark.parametrize('status, answer', [
        (507, {"code": "disk_full", "detail": "The manager's disk is full."}),
        (400, {"code": "scene_limit", "detail": "Your scenes may take 1 GB."}),
    ], ids=['disk-full', 'scene-limit'])
    def test_a_scene_the_manager_has_no_room_for_is_not_sent(self, env, status, answer):
        """The manager's sentence is the error; no project is made and nothing is uploaded."""
        env.manager.answers[CHECK] = (status, answer)
        assert _finish(env.make(**NEW).start())[-1] == ('error', answer['detail'])
        assert env.manager.calls == [CHECK]
        assert _outbox(env) == []

    @pytest.mark.parametrize('status', [403, 404])
    def test_a_manager_that_does_not_know_the_check_gets_the_upload(self, env, status):
        """An older manager refuses the check's address; the send goes on as without it."""
        env.manager.answers[CHECK] = (status, {"detail": "Not allowed for a Blender connection."})
        assert _finish(env.make().start())[-1][0] == 'done'
        assert env.manager.calls == [CHECK, ASSETS, JOBS]

    @pytest.mark.parametrize('error', [ConnectionResetError, ConnectionAbortedError, BrokenPipeError])
    def test_an_upload_that_breaks_does_not_say_the_manager_is_unreachable(self, env, error):
        """The connection was open, so the sentence names the upload, the same one on every system."""
        def cut(conn):
            if conn.path == ASSETS[1]:
                raise error("cut")

        env.manager.hook = cut
        assert _finish(env.make().start())[-1] == (
            'error', "The connection to the manager broke during the upload: the connection was reset. Try again.")

    def test_pf_e13_for_a_new_project_stops_before_upload(self, env):
        """BA-UP-1 step 3 / PF-E13: a new project whose series cannot open the file stops the send before any
        upload; the project stays and is posted."""
        env.manager.answers[CREATE] = (201, dict(PROJECT, blender_version_details={"major": 4, "minor": 2}))
        msgs = _finish(env.make(dict(blender_version=(5, 3, 0)), **NEW).start())
        assert ('project', {"id": PID, "name": "Shot project", "series": (4, 2)}) in msgs
        [findings] = [m[1] for m in msgs if m[0] == 'findings']
        assert [f.code for f in findings] == ['PF-E13']
        assert msgs[-1] == ('error', findings[0].text)
        assert env.manager.calls == [CHECK, CREATE]
        assert _outbox(env) == []

    def test_child_that_cannot_start_is_a_pack_failure(self, env):
        """BA-PK-1: a Blender binary that cannot be started is "Packing failed: ...", never an unexpected error."""
        env.popen.start_error = FileNotFoundError(2, "No such file or directory")
        msgs = _finish(env.make().start())
        assert msgs[-1][0] == 'error' and msgs[-1][1].startswith("Packing failed: ")
        assert env.manager.calls == []
        assert _outbox(env) == []

    def test_created_project_without_uuid_stops_before_upload(self, env):
        """BA-UP-4 / BA-UP-5: a created project's id goes into a form field and a URL, so a non-UUID id is an
        error and nothing is uploaded."""
        env.manager.answers[CREATE] = (201, dict(PROJECT, id="../p-1"))
        msgs = _finish(env.make(**NEW).start())
        assert msgs[-1] == ('error', "The manager's answer has no valid project id.")
        assert env.manager.calls == [CHECK, CREATE]
        assert _outbox(env) == []

    def test_findings_pause_keeps_the_work_folder_fresh(self, env, monkeypatch):
        """BA-UP-1 step 3 / BA-PK-1: while it waits for Send anyway the task touches its work folder (keep-alive),
        so clean_outbox in another Blender does not remove it."""
        touched = []
        task = env.make()

        def touch(workdir):
            touched.append(workdir)
            task.resume()

        monkeypatch.setattr(send, 'KEEPALIVE_INTERVAL', 0.001)
        monkeypatch.setattr(pack_child, 'touch_workdir', touch)
        env.popen.report = good_report(leftover=[leftover(OUTSIDE_VDB, "volume")])
        msgs = _finish(task.start())
        assert msgs[-1][0] == 'done'
        assert touched[0] == os.path.dirname(env.popen.procs[0].argv[-3])

    @pytest.mark.parametrize('answer, final, calls', [
        ('resume', 'done', [CHECK, CHECK, ASSETS, JOBS]),
        ('cancel', 'cancelled', [CHECK]),
    ], ids=['send-anyway', 'cancel'])
    def test_new_leftovers_pause_for_send_anyway(self, env, answer, final, calls):
        """BA-UP-1 step 3 / PF-W6: new leftovers post findings and wait for Send anyway; Cancel ends the wait."""
        env.popen.report = good_report(leftover=[leftover(OUTSIDE_VDB, "volume")])
        task = env.make().start()
        paused = _until(task, 'findings')
        assert [f.code for f in paused[-1][1]] == ['PF-W6']
        assert env.manager.calls == [CHECK]
        getattr(task, answer)()
        msgs = _finish(task)
        assert msgs[-1][0] == final
        assert env.manager.calls == calls


def _project_folder(tmp_path, names):
    folder = tmp_path / "work" / "shot"
    for name in names:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode("utf-8"))
    return folder


def _uploaded_zip(env):
    body = bytes(env.manager.conn_for('/api/assets/').body)
    start, end = body.index(b"PK\x03\x04"), body.rindex(b"\r\n--sethlans-")
    return body, zipfile.ZipFile(io.BytesIO(body[start:end]))


class TestSendZip:
    def test_leftovers_in_the_project_folder_are_sent_in_a_zip(self, env, tmp_path):
        """BA-ZIP-1 / BA-ZIP-4: an image sequence inside the .blend's folder is zipped with the packed copy and sent
        as scene.zip, with blend_path naming the .blend in it; the stage shows the zip's share; outbox removed."""
        folder = _project_folder(tmp_path, ["seq/f_0001.png", "seq/f_0002.png", "notes.txt"])
        blend = str(folder / "shot.blend")
        env.popen.report = good_report(leftover=[leftover(folder / "seq" / "f_0001.png", "image", sequence="image")])
        msgs = _finish(env.make(dict(filepath=blend), blend_path=blend).start())
        assert msgs[-1][0] == 'done'
        assert ('stage', "Zipping the project folder… 100 %") in msgs
        body, uploaded = _uploaded_zip(env)
        assert b'filename="scene.zip"' in body
        assert b'name="blend_path"\r\n\r\nshot.blend\r\n' in body
        assert uploaded.namelist() == ["shot.blend", "seq/f_0001.png", "seq/f_0002.png"]
        assert uploaded.read("shot.blend") == COPY_BYTES
        assert _outbox(env) == []

    def test_files_the_zip_leaves_out_pause_for_send_anyway(self, env, tmp_path):
        """BA-ZIP-3 / BA-UP-1 step 3 / BA-PK-1: a leftover whose name the manager refuses is left out of the zip
        and listed under PF-W2 after packing, and a cut child list adds its PF-W2; the send waits for Send anyway,
        then uploads the zip without it."""
        folder = _project_folder(tmp_path, ["seq/f_0001.png", "tex/ABC~1.png"])
        blend = str(folder / "shot.blend")
        env.popen.report = good_report(leftover=[leftover(folder / "seq" / "f_0001.png", "image", sequence="image"),
                                                 leftover(folder / "tex" / "ABC~1.png", "image")], truncated=True)
        task = env.make(dict(filepath=blend), blend_path=blend).start()
        found, cut = _until(task, 'findings')[-1][1]
        assert (found.code, [item.path for item in found.items]) == ('PF-W2', [str(folder / "tex" / "ABC~1.png")])
        assert cut.code == 'PF-W2' and cut.text.startswith("The packed copy's list of files")
        task.resume()
        assert _finish(task)[-1][0] == 'done'
        assert _uploaded_zip(env)[1].namelist() == ["shot.blend", "seq/f_0001.png"]

    def test_zip_surely_over_10_gib_stops_before_it_is_written(self, env, tmp_path, monkeypatch):
        """BA-ZIP-4 / PF-E10: when the packed copy and the stored files alone pass the upload limit (lowered here),
        the send stops with the zip's PF-E10 text before any zip is written or anything is sent."""
        monkeypatch.setattr(preflight, 'MAX_SCENE_BYTES', 40)
        folder = _project_folder(tmp_path, ["seq/f_0001.png"])
        blend = str(folder / "shot.blend")
        env.popen.report = good_report(leftover=[leftover(folder / "seq" / "f_0001.png", "image", sequence="image")])
        msgs = _finish(env.make(dict(filepath=blend), blend_path=blend).start())
        [findings] = [m[1] for m in msgs if m[0] == 'findings']
        assert [f.code for f in findings] == ['PF-E10']
        assert findings[0].text.startswith("The zip of the project folder is ")
        assert not any(m[0] == 'stage' and m[1].startswith("Zipping") for m in msgs)
        assert env.manager.calls == []
        assert _outbox(env) == []

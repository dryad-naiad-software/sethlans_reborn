# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``core/child_main.py``: the background process's request checks, cancel line, end-of-file, long pause, cancel while
zipping, secrets and the real process (test 17: UP-SND-1 to -3, UP-NET-6)."""
import json
import os
import sys
import threading

import pytest

from tests.unit.unreal_plugin._child_fakes import status_of

WAIT = 10  # a bound for a wait that must end at once; it never decides a result


def _request(action="x", **changes):
    body = {'action': action, 'project_dir': os.path.abspath("proj"), 'store_folder': os.path.abspath("store"),
            'values': {}}
    return json.dumps({**body, **changes}).encode("utf-8") + b"\n"


class Child:
    """``main`` in a thread over a real pipe, as the editor drives the process."""

    def __init__(self, plugin, tmp_path, actions, line=None):
        self.plugin, self.work = plugin, tmp_path / "child_work"
        self.work.mkdir()
        read, self.write_fd = os.pipe()
        self.stream = os.fdopen(read, "rb")
        self.code = []
        self.thread = threading.Thread(target=lambda: self.code.append(
            plugin.core("child_main").main(["child", str(self.work)], self.stream, actions)))
        self.thread.start()
        line = line if line is not None else _request(next(iter(actions)))
        self.feeder = threading.Thread(target=self._feed, args=(line,), daemon=True)
        self.feeder.start()

    def _feed(self, line):
        """The request line (it may be larger than the pipe, and unread when the request is refused)."""
        try:
            view = memoryview(line)
            while view:
                view = view[os.write(self.write_fd, view):]
            if not line.endswith(b"\n"):
                self.close_stdin()
        except OSError:
            pass

    def send(self, data):
        self.feeder.join(WAIT)
        os.write(self.write_fd, data)

    def close_stdin(self):
        fd, self.write_fd = self.write_fd, None
        if fd is not None:
            os.close(fd)

    def finish(self):
        self.thread.join(WAIT)
        assert not self.thread.is_alive()
        self.close_stdin()
        self.feeder.join(WAIT)
        self.stream.close()
        return status_of(self.work)


@pytest.fixture
def child(plugin, tmp_path):
    started = []

    def make(actions, line=None):
        started.append(Child(plugin, tmp_path, actions, line))
        return started[-1]

    yield make
    for each in started:
        each.close_stdin()
        each.thread.join(WAIT)
        each.feeder.join(WAIT)
        each.stream.close()


@pytest.mark.parametrize("line", [
    b"", b"not json\n", b"[]\n", _request(extra=1), _request(action="nope"), _request(values=[]),
    _request(store_folder=""), _request(project_dir=3), b'{"action": "x"' + b" " * 10,
    _request(action=[]), _request(project_dir=""),
    _request(project_dir="proj"), _request(store_folder="f"),
], ids=["empty", "not json", "not an object", "extra key", "unknown action", "values a list", "no store folder",
        "project_dir a number", "no newline", "action a list",
        "no project folder", "relative project folder", "relative store folder"])
def test_anything_but_the_request_is_refused_with_a_failed_status(child, line):
    """UP-SND-1: no line, a bad line, extra keys, an unknown action or no newline end ``failed``; exit 0."""
    run = child({'x': lambda ctx, values: {}}, line)
    status = run.finish()
    assert (status['state'], run.code) == ("failed", [0]) and status['error']


def test_a_too_long_request_line_is_refused(child):
    """UP-SND-1: at most 1 MiB."""
    run = child({'x': lambda ctx, values: {}}, _request(values={'pad': "a" * (1024 * 1024)}))
    assert run.finish()['state'] == "failed"


class _Started(list):
    """The contexts an action was run with."""


def _blocker(started, release=None):
    """An action that waits for a cancel (or for ``release``); ``started`` is a list that gets its context and an
    event (as its ``entered`` attribute) set once it runs."""
    started.entered = threading.Event()

    def run(ctx, values):
        started.append(ctx)
        started.entered.set()
        if release is None:
            ctx.cancel_event.wait(WAIT)
        else:
            release.wait(WAIT)
        ctx.check_cancel()
        return {'finished': True}
    return run


def test_a_cancel_line_on_stdin_cancels(child):
    """UP-SND-3: ``cancel`` on stdin ends the action ``cancelled`` at once (the join is bounded by 10 s, not by the result)."""
    run = child({'x': _blocker(_Started())})
    run.send(b"cancel\n")
    status = run.finish()
    assert (status['state'], status['error'], run.code) == ("cancelled", "Cancelled.", [0])


def test_end_of_file_on_stdin_cancels(child):
    """UP-SND-3: the editor closed or crashed (the OS closed the pipe): the action is cancelled."""
    started = _Started()
    run = child({'x': _blocker(started)})
    assert started.entered.wait(WAIT)  # the request line was read, so closing now is end-of-file during the action
    run.close_stdin()
    assert run.finish()['state'] == "cancelled"


def test_a_long_pause_with_stdin_open_does_not_cancel(child):
    """UP-SND-3: a stalled editor never cancels: while stdin is open and silent the flag stays unset (ordered by events)."""
    contexts, release = _Started(), threading.Event()
    run = child({'x': _blocker(contexts, release)})
    run.send(b"some other line\n")
    assert contexts.entered.wait(WAIT) and not contexts[0].cancel_event.is_set()
    release.set()
    status = run.finish()
    assert (status['state'], status['result']) == ("done", {'finished': True})


def test_a_cancel_while_zipping_removes_the_part_file(plugin, send_world, tmp_path, monkeypatch, child):
    """UP-SND-3, UP-ZIP-3: ``cancel`` on stdin while the zip is written: ended ``cancelled``, no ``.part`` on the share,
    and the status named the ``.part`` as soon as it existed."""
    world = send_world
    made, original = threading.Event(), plugin.core("child_status").Context.set_partial

    def set_partial_then_wait(self, path):
        original(self, path)
        made.set()
        self.cancel_event.wait(WAIT)

    monkeypatch.setattr(plugin.core("child_status").Context, "set_partial", set_partial_then_wait)
    monkeypatch.setattr(plugin.core("send"), "connect", lambda ctx: (world.client, plugin.core("store").Connection(
        "https://192.0.2.10:8080", "ab" * 32, "sbt_" + "t" * 43, 1, "artist", "pc")))
    request = _request("send", project_dir=str(world.project), store_folder=str(world.store), values=world.values())
    run = child({'send': plugin.core("send").run_send}, request)
    assert made.wait(WAIT)
    run.send(b"cancel\n")
    status = run.finish()
    assert (status['state'], status['partial_path'].endswith(".part")) == ("cancelled", True)
    assert not [name for name in os.listdir(world.share / "sethlans-uploads")]
    assert status['result']['project']['created'] is True


def test_the_code_never_reaches_the_status_even_in_an_unexpected_error(child):
    """UP-SND-2, UP-NET-6: the pairing code, the fingerprint and the token are replaced by ``***`` in an error text."""
    def boom(ctx, values):
        raise RuntimeError(f"failed with {values['code']} and {values['fingerprint']}")

    values = {'code': "ABCD2345", 'fingerprint': "ab" * 32}
    run = child({'redeem': boom}, _request("redeem", values=values))
    status = run.finish()
    text = (run.work / "status.json").read_text("utf-8")
    assert status['state'] == "failed" and "***" in status['error']
    assert "ABCD2345" not in text and "ab" * 32 not in text


def test_a_redeem_keeps_the_code_and_the_token_out_of_every_file_of_the_work_folder(child, plugin, client_home, monkeypatch):
    """UP-NET-6, UP-SND-2: the code is only in memory and the token only in the store: no file of the work folder
    (status and log) holds either, and the result names neither."""
    store_folder = client_home / "AppData" / "Local" / "Sethlans" / "unreal-plugin"
    store_folder.mkdir(parents=True, mode=0o700)
    token = "sbt_" + "k" * 43

    class Pairing:
        def __init__(self, *args):
            pass

        def redeem(self, code, computer_name, client_version, unreal_version):
            assert (code, client_version, unreal_version) == ("ABCD2345", "0.0.0", "5.8.4-58902052")
            return {'token': token, 'token_id': 5, 'name': computer_name, 'username': "artist", 'addon_version': "0.0.0"}

    monkeypatch.setattr(plugin.core("actions"), "UnrealClient", Pairing)
    values = {'manager_url': "https://192.0.2.10:8080", 'fingerprint': "ab" * 32, 'code': "abcd-2345",
              'client_version': "0.0.0", 'unreal_version': "5.8.4-58902052"}
    run = child({'redeem': plugin.core("actions").redeem}, _request("redeem", store_folder=str(store_folder), values=values))
    status = run.finish()
    assert (status['state'], status['result']['username']) == ("done", "artist")
    for name in os.listdir(run.work):
        data = (run.work / name).read_bytes()
        assert all(secret not in data for secret in (b"ABCD2345", b"abcd-2345", token.encode(), b"ab" * 32))
    assert plugin.core("store").load(str(store_folder)).token == token


def test_a_real_child_process_answers_one_request_and_exits_zero(plugin, client_home, tmp_path):
    """UP-SND-1: ``python -I child_main.py <work>`` reads its request on stdin, writes the status and exits 0.

    Only this test's own process is ever killed: on a timeout or any other failure, in ``finally``."""
    import subprocess
    store_folder = client_home / "AppData" / "Local" / "Sethlans" / "unreal-plugin"
    store_folder.mkdir(parents=True, mode=0o700)
    work = tmp_path / "w"
    work.mkdir()
    script = os.path.join(plugin.root, "sethlans_unreal", "core", "child_main.py")
    proc = subprocess.Popen([sys.executable, "-I", script, str(work)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)
    try:
        out, _err = proc.communicate(_request("disconnect", store_folder=str(store_folder)), timeout=WAIT)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(WAIT)
    assert (proc.returncode, out) == (0, b"")
    status = status_of(work)
    assert (status['state'], status['result']) == ("done", {'revoked': False})


def test_a_child_that_raised_still_exits_with_code_one(plugin, tmp_path):
    """The child always exits (M1): a ``main`` that raises (here: no work folder to write the status in) ends the
    process with code 1 through ``os._exit``, after printing the traceback to its log."""
    import subprocess
    script = os.path.join(plugin.root, "sethlans_unreal", "core", "child_main.py")
    proc = subprocess.Popen([sys.executable, "-I", script, str(tmp_path / "missing")], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        out, _err = proc.communicate(b"", timeout=WAIT)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(WAIT)
    assert proc.returncode == 1 and b"FileNotFoundError" in out


def test_main_does_not_delete_stale_parts_itself(plugin, tmp_path, client_home):
    """UP-SND-3 (M2): only ``scan`` and ``send`` clear the stale list, after the share answered; ``main`` does not."""
    folder = client_home / "AppData" / "Local" / "Sethlans" / "unreal-plugin"
    folder.mkdir(parents=True, mode=0o700)
    share = tmp_path / "share"
    (share / "up").mkdir(parents=True)
    part = share / "up" / "A.zip.part"
    part.write_bytes(b"x")
    plugin.core("child_cleanup").add_stale(str(folder), str(tmp_path / "proj"), str(part), str(share), "up")
    request = _request("x", project_dir=str(tmp_path / "proj"), store_folder=str(folder))
    read, write = os.pipe()
    os.write(write, request)
    work = tmp_path / "w3"
    work.mkdir()
    stream = os.fdopen(read, "rb")
    code = plugin.core("child_main").main(["c", str(work)], stream, {'x': lambda ctx, values: {}})
    os.close(write)
    stream.close()
    assert code == 0 and part.exists() and (folder / "stale-parts.json").exists()


def test_a_short_code_stays_readable_in_the_refusal_text(child, plugin, client_home):
    """Redaction: ``main`` pre-seeds no forms for a text that is no code, so the refusal keeps its letters and hyphens."""
    values = {'manager_url': "https://192.0.2.10:8080", 'fingerprint': "ab" * 32, 'code': "code",
              'client_version': "0.0.0", 'unreal_version': "5.8.4-58902052"}
    folder = client_home / "AppData" / "Local" / "Sethlans" / "unreal-plugin"
    folder.mkdir(parents=True, mode=0o700)
    run = child({'redeem': plugin.core("actions").redeem}, _request("redeem", store_folder=str(folder), values=values))
    error = run.finish()['error']
    assert error == "The code never contains I, L, O or U." and "***" not in error

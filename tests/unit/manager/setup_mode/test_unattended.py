# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``setup_mode.unattended``: ``run_manager --setup --answers`` (FR-SM-6, FR-UA-4, -5, -6, -7).
Every collaborator is mocked: the log set-up, the lock, the settings file, the answers
reader and loader, ``answers_used``, ``--setup-cards`` and ``submit.apply_answers``. The real process is
in ``tests/integration/manager/setup_mode/test_setup_answers_integration.py``.
"""
import contextlib
import io
import json
from types import SimpleNamespace

import pytest

from sethlans_manager.setup_mode import answers_used, submit, unattended, worker_cli
from sethlans_manager.setup_mode.validate_worker import WorkerCliFailure
from shared.answers_trust import CheckedFile
from shared.file_lock import FileLockTimeoutError

SECRET = "Plain-Secret-For-Tests-9f2c"
DATA = f"[setup]\nmode = manager\n[admin]\npassword = {SECRET}\n".encode()
VALUES = {"setup": {"mode": "manager"}, "admin": {"username": "boss", "password": SECRET}}
SAVED = submit.Outcome(200, b"{}", saved=True)
INVALID = submit.invalid({"admin.password": ["This password is too short."]})
UNWRITABLE = submit.settings_unwritable("Could not write the settings file X.")


@pytest.fixture
def parts(mocker, monkeypatch):
    """Every collaborator of ``unattended.run``, answering a valid ``manager`` file by default."""
    monkeypatch.setattr(unattended.logging_setup, "configure", lambda config: None)
    monkeypatch.setattr(unattended.logging_setup, "build_logging", lambda name: {"file": name})
    monkeypatch.setattr(unattended, "ensure_owner_only_dir", lambda folder: folder)
    monkeypatch.setattr(unattended, "file_lock", lambda path, timeout: contextlib.nullcontext())
    found = SimpleNamespace(
        finished=mocker.patch.object(unattended.settings_file, "setup_finished", return_value=None),
        read=mocker.patch.object(unattended.answers, "read_file", return_value=CheckedFile(DATA, ())),
        find=mocker.patch.object(unattended.answers_used, "find", return_value=None),
        record=mocker.patch.object(unattended.answers_used, "record"),
        load=mocker.patch.object(unattended.answers, "load", return_value=(VALUES, [])),
        cards=mocker.patch.object(unattended, "fresh_cards", return_value={"cards": []}),
        context=mocker.patch.object(unattended, "_context", side_effect=lambda cards: ("ctx", cards)),
        apply=mocker.patch.object(unattended.submit, "apply_answers", return_value=SAVED),
        pending=mocker.patch.object(unattended.leftovers, "remove_pending_setup"),
        logger=mocker.patch.object(unattended, "logger"),
    )
    return found


def _run(path="answers.ini"):
    out = io.StringIO()
    code = unattended.run(path, stdout=out)
    lines = out.getvalue().splitlines()
    assert len(lines) == 1, lines
    return code, json.loads(lines[0])


class TestSkips:

    @pytest.mark.parametrize("exists", [True, False], ids=["file-there", "no-file"])
    def test_finished_setup_applies_nothing_and_reads_no_file(self, parts, mocker, exists):
        """Decision 2026-11-29 b: setup already finished: exit 0, skipped, the answers file is not even read.
        FR-UA-4: when the file is there, the warning that it holds secrets is still logged."""
        parts.finished.return_value = "manager_worker"
        mocker.patch.object(unattended.os.path, "lexists", return_value=exists)
        code, result = _run()
        assert code == 0
        assert result == {"ok": True, "mode": "manager_worker", "errors": [], "skipped": unattended.SKIP_FINISHED}
        parts.read.assert_not_called()
        parts.apply.assert_not_called()
        warned = [call.args[0] for call in parts.logger.warning.call_args_list]
        assert (unattended.SECRETS_WARNING in warned) is exists

    def test_file_already_used_applies_nothing(self, parts, monkeypatch):
        """FR-UA-6, decision 2026-11-29 b: path and SHA-256 in answers_used: exit 0, skipped, nothing applied."""
        monkeypatch.setenv("SETHLANS_SETUP_ADMIN_USERNAME", "boss")
        parts.find.return_value = {"used_at": "2026-11-29T10:00:00+00:00"}
        code, result = _run()
        assert code == 0 and result["ok"] is True and result["mode"] == "manager"
        assert "2026-11-29T10:00:00+00:00" in result["skipped"]
        parts.find.assert_called_once()
        assert parts.find.call_args.args[1] == answers_used.digest(DATA)
        parts.load.assert_not_called()
        parts.apply.assert_not_called()
        parts.record.assert_not_called()
        assert "SETHLANS_SETUP_ADMIN_USERNAME" not in unattended.os.environ


class TestExitCodes:

    def test_an_unusable_settings_file_is_a_failure_before_anything_is_applied(self, parts, mocker):
        """#928: the file may hold a finished setup, so nothing is read, applied or recorded; the result says why."""
        mocker.patch.object(unattended.settings_file, "setup_status", return_value=(None, "sethlans.ini is not yours"))
        code, result = _run()
        assert code == 2 and result["errors"] == ["sethlans.ini is not yours"]
        parts.read.assert_not_called()
        parts.apply.assert_not_called()

    @pytest.mark.parametrize("outcome, code", [(SAVED, 0), (INVALID, 1), (UNWRITABLE, 2)],
                             ids=["saved", "invalid-400", "failure-500"])
    def test_apply_outcome(self, parts, outcome, code):
        """FR-UA-5: 0 saved, 1 for a 400 outcome, 2 for a 500 outcome; only a save is recorded (FR-UA-6)."""
        parts.apply.return_value = outcome
        got, result = _run()
        assert got == code and result["ok"] is (code == 0)
        assert parts.record.call_count == (1 if code == 0 else 0)
        if code == 1:
            assert result["errors"] == ["[admin] password: This password is too short."]

    @pytest.mark.parametrize("step, code", [
        pytest.param("refused-file", 1, id="refused-file"),
        pytest.param("load-problems", 1, id="load-problems"),
        pytest.param("lock-busy", 2, id="lock-busy"),
        pytest.param("used-list-broken", 2, id="used-list-broken"),
        pytest.param("unexpected", 2, id="unexpected"),
        pytest.param("log-unopenable", 2, id="log-unopenable"),
    ])
    def test_refusals_and_failures(self, parts, monkeypatch, step, code):
        """FR-UA-3, FR-UA-5: a refused file or invalid answers exit 1; a failure exits 2; always one result line."""
        if step == "refused-file":
            parts.read.return_value = CheckedFile(None, ("The answers file X can be read by Everyone.",))
        elif step == "load-problems":
            parts.load.return_value = ({}, ["The answers file: bogus is not a key of [admin]."])
        elif step == "lock-busy":
            def busy(path, timeout):
                raise FileLockTimeoutError("held")
            monkeypatch.setattr(unattended, "file_lock", busy)
        elif step == "used-list-broken":
            parts.find.side_effect = answers_used.UsedListError("The list of used answers files X is not readable.")
        elif step == "unexpected":
            parts.apply.side_effect = RuntimeError("boom")
        else:
            monkeypatch.setattr(unattended.logging_setup, "build_logging", _raise(PermissionError("denied")))
        got, result = _run()
        assert got == code and result["ok"] is False and result["errors"]
        parts.record.assert_not_called()

    def test_failed_setup_cards_is_the_worker_outcome(self, parts):
        """FR-WZ-2 via FR-SM-6: a broken --setup-cards is exit 2, nothing applied."""
        parts.load.return_value = ({"setup": {"mode": "worker"}}, [])
        broken = worker_cli.CliResult(worker_cli.CARDS, error=worker_cli.TIMED_OUT, broken=True, message="late")
        parts.cards.side_effect = WorkerCliFailure(broken)
        code, result = _run()
        assert code == 2 and result["mode"] == "worker"
        parts.apply.assert_not_called()

    def test_record_failure_after_a_save_still_exits_0(self, parts):
        """FR-UA-6: setup is saved (and finished, so not applied again); a failed record is logged, not fatal."""
        parts.record.side_effect = OSError("disk full")
        code, result = _run()
        assert code == 0 and result == {"ok": True, "mode": "manager", "errors": []}
        assert parts.logger.error.called


def _raise(exc):
    def fail(*args, **kwargs):
        raise exc
    return fail


class TestApplyPath:

    @pytest.mark.parametrize("mode, cards_calls", [("manager", 0), ("worker", 1), ("manager_worker", 1)])
    def test_one_apply_path_and_one_cards_run(self, parts, mode, cards_calls):
        """FR-SM-6, FR-UA-7: submit.apply_answers is the apply path; --setup-cards runs once in the worker
        modes and its answer goes into the Context (so validation does not run it again)."""
        parts.load.return_value = ({"setup": {"mode": mode}}, [])
        _run()
        assert parts.cards.call_count == cards_calls
        form, ctx, host = parts.apply.call_args.args
        assert form == {"mode": mode}
        assert ctx == ("ctx", {"cards": []} if cards_calls else None)
        assert host == unattended.REQUEST_HOST

    def test_context_has_no_setup_port_and_the_loopback_ports_reserved(self, mocker, monkeypatch):
        """FR-SM-6: Context(stored, setup_port=0, reserved_ports=<loopback ports>): no port is exempt;
        FR-UA-2: ``answers_file`` is set here only, so only an answers file may give password_hash."""
        from sethlans_manager import waitress_config

        monkeypatch.setattr(waitress_config, "get_waitress_public_port", lambda path: 18090)
        monkeypatch.setattr(waitress_config, "get_waitress_internal_port", lambda path: 18088)
        mocker.patch.object(unattended.settings_file, "read_settings", return_value="stored")
        ctx = unattended._context({"cards": []})
        assert (ctx.stored, ctx.setup_port, ctx.reserved_ports, ctx.cards_answer, ctx.answers_file) == \
            ("stored", 0, {18090, 18088}, {"cards": []}, True)

    def test_secrets_warning_and_pending_setup_removed(self, parts):
        """FR-UA-4, FR-SM-7: the run warns that the file holds secrets, and removes a leftover pending_setup.json."""
        _run()
        warned = [call.args for call in parts.logger.warning.call_args_list]
        assert (unattended.SECRETS_WARNING, unattended.Path(unattended.os.path.abspath("answers.ini"))) in warned
        parts.pending.assert_called_once_with()


ENROLLED = {"enrolled": True, "kept_enrollment": False, "manager_url": "https://farm:8080", "manager_id": "m-1",
            "manager_name": "Farm", "cert_fingerprint": "AB:CD", "status": "pending"}
KEPT = dict(ENROLLED, enrolled=False, kept_enrollment=True, cert_fingerprint=None, status=None)


@pytest.mark.parametrize("worker, note", [
    pytest.param(ENROLLED, "The worker enrolled with Farm at https://farm:8080 (manager id m-1, status pending); "
                 "compare its pinned certificate fingerprint AB:CD with the manager's.", id="enrolled"),
    pytest.param(KEPT, "The worker kept its enrollment with Farm at https://farm:8080.", id="kept"),
    pytest.param(dict(ENROLLED, enrolled=False), "The worker is not enrolled with a manager.", id="not-enrolled"),
    pytest.param(None, None, id="no-worker"),
])
def test_a_save_logs_what_the_finish_page_shows(parts, worker, note):
    """FR-WZ-8 via FR-SM-6, FR-SM-7, FR-SEC-9: with no finish page, the plan's warnings, each leftover and the
    worker's enrollment (with the pinned fingerprint) go to the log at WARNING; the result line is unchanged."""
    body = {"ok": True, "warnings": ["Only 3 GB are free."], "leftovers": ["C:/old/topology.json"], "worker": worker}
    parts.apply.return_value = submit.Outcome(200, json.dumps(body).encode(), saved=True)
    code, result = _run()
    assert code == 0 and result == {"ok": True, "mode": "manager", "errors": []}
    warned = [" ".join(str(arg) for arg in call.args) for call in parts.logger.warning.call_args_list]
    assert any(line.endswith("Only 3 GB are free.") for line in warned)
    assert any(line.endswith("C:/old/topology.json") for line in warned)
    worker_lines = [line for line in warned if "The worker" in line]
    assert worker_lines == ([f"%s {note}"] if note else [])

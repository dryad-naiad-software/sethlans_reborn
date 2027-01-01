# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``run_manager --setup --answers <file>``: setup from an answers file, with no page (FR-SM-6, FR-UA).

Steps, all logged to ``<settings>/logs/unattended-setup.log`` (and stderr):

1. Under the lock ``<settings>/setup/answers_used.lock`` (a second run at
   the same time fails at once): a ``sethlans.ini`` that exists but
   cannot be used is a failure before anything else (#928). Setup already finished
   (``settings_file.setup_finished``) means nothing is applied, and the
   answers file is not even read; the
   FR-UA-4 warning is still logged when it exists.
2. The leftover ``pending_setup.json`` is deleted (FR-SM-7). The answers
   file is read once through ``read_checked`` (FR-UA-3), with a warning
   that it holds secrets and should be deleted (FR-UA-4). Sethlans never
   writes, copies or rewrites it.
3. Its path and SHA-256 already in ``setup/answers_used``: skipped.
4. The file and the ``SETHLANS_SETUP_*`` env vars are loaded
   (``answers``); in a worker mode ``--setup-cards`` runs once and its
   answer serves both the ``cards`` mapping and validation
   (``Context.cards_answer``); the answers become the form's
   (``answers_map``).
5. ``submit.apply_answers``, the one apply path of the setup page, with
   ``Context(stored, setup_port=0, reserved_ports=<the loopback ports>,
   answers_file=True)``: no port is setup's own here, since nothing
   listens; ``answers_file`` allows ``[admin] password_hash``,
   which the page never does.
6. Saved: what the setup page's finish page would show is logged at
   WARNING (the plan's warnings, the FR-SM-7 leftovers, the worker's
   enrollment with the pinned certificate fingerprint, FR-SEC-9), and the
   file is recorded in ``setup/answers_used`` (FR-UA-6).

No setup token is read (FR-SM-5 is for the page) and no server starts.
The result is one JSON line on stdout and the exit code (``result_line``).
Neither it nor the log holds a secret: only validation sentences, paths,
the mode and card keys are logged, never the answers' values.
"""
import json
import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from django.views.decorators.debug import sensitive_variables

from shared import settings_file
from shared.file_lock import FileLockTimeoutError, file_lock
from shared.settings_file_io import ensure_owner_only_dir

from sethlans_manager.setup_mode import answers, answers_map, answers_used, leftovers, logging_setup, submit
from sethlans_manager.setup_mode.result_line import EXIT_FAILED, EXIT_INVALID, EXIT_SAVED, emit
from sethlans_manager.setup_mode.validate import Context
from sethlans_manager.setup_mode.validate_worker import WORKER_MODES, WorkerCliFailure, fresh_cards

logger = logging.getLogger(__name__)

LOCK_NAME = "answers_used.lock"
REQUEST_HOST = "localhost"  # only names the manager in the finish body, which is not printed
SECRETS_WARNING = ("The answers file %s may hold passwords or keys: delete it, or remove the secrets from it, "
                   "now that setup has read it. Sethlans never changes or copies it.")
SKIP_FINISHED = "Setup is already finished; to set up again, run Reset setup (--reset-setup) first."
SKIP_USED = ("This answers file was already applied on {when}; to apply answers again, run Reset setup "
             "(--reset-setup) and edit the file.")


@dataclass
class Result:
    code: int
    mode: Optional[str] = None
    errors: List[str] = field(default_factory=list)
    skipped: Optional[str] = None


def _invalid(mode, errors) -> Result:
    return Result(EXIT_INVALID, mode, list(errors))


def _failed(mode, *errors) -> Result:
    return Result(EXIT_FAILED, mode, list(errors))


def _skip(mode, why: str) -> Result:
    logger.info("Nothing applied: %s", why)
    return Result(EXIT_SAVED, mode, skipped=why)


def _from_outcome(outcome: submit.Outcome, mode) -> Result:
    if outcome.saved:
        return Result(EXIT_SAVED, mode)
    code = EXIT_INVALID if outcome.status == 400 else EXIT_FAILED
    return Result(code, mode, answers_map.outcome_errors(outcome.body))


def _worker_note(worker: dict) -> str:
    """The finish page's worker line, as text (FR-SEC-9: the pinned fingerprint to compare)."""
    where = f"{worker.get('manager_name') or 'the manager'} at {worker.get('manager_url') or 'an unknown address'}"
    if worker.get("enrolled"):
        return (f"The worker enrolled with {where} (manager id {worker.get('manager_id')}, status "
                f"{worker.get('status')}); compare its pinned certificate fingerprint "
                f"{worker.get('cert_fingerprint')} with the manager's.")
    if worker.get("kept_enrollment"):
        return f"The worker kept its enrollment with {where}."
    return "The worker is not enrolled with a manager."


def _log_finish(body: bytes) -> None:
    """Log at WARNING what the finish page would show: warnings, leftovers, the worker's enrollment."""
    try:
        finish = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):  # pragma: no cover - submit always encodes a JSON object
        return
    for warning in finish.get("warnings") or ():
        logger.warning("%s", warning)
    for leftover in finish.get("leftovers") or ():
        logger.warning("A file of an earlier setup is left and no longer used; it may be deleted: %s", leftover)
    if isinstance(finish.get("worker"), dict):
        logger.warning("%s", _worker_note(finish["worker"]))


def _context(cards_answer) -> Context:
    from sethlans_manager.waitress_config import get_waitress_internal_port, get_waitress_public_port

    ini_path = settings_file.settings_path()
    stored = settings_file.read_settings(ini_path)
    reserved = {get_waitress_public_port(ini_path), get_waitress_internal_port(ini_path)}
    return Context(stored, 0, reserved, cards_answer=cards_answer, answers_file=True)


@sensitive_variables("values", "form")
def _apply(values, mode) -> Result:
    """Steps 4 and 5 on the loaded answers."""
    cards_answer = None
    if mode in WORKER_MODES:
        try:
            cards_answer = fresh_cards()
        except WorkerCliFailure as failure:
            logger.warning("Setup not saved: the worker program answered %s", failure.result.error)
            return _from_outcome(submit.worker_failure(failure.result), mode)
    form, problems = answers_map.to_form(values, cards_answer)
    if problems:
        return _invalid(mode, problems)
    try:
        ctx = _context(cards_answer)
    except (settings_file.SettingsFileError, OSError) as exc:
        return _failed(mode, f"The settings file could not be read: {exc}")
    outcome = submit.apply_answers(form, ctx, REQUEST_HOST)
    if outcome.saved:
        _log_finish(outcome.body)
    return _from_outcome(outcome, mode)


@sensitive_variables("checked", "values")
def _locked(path: Path) -> Result:
    """Steps 1 to 6, under the lock."""
    finished = settings_file.setup_finished()
    if finished:
        if os.path.lexists(path):  # not read, but it still holds secrets (FR-UA-4)
            logger.warning(SECRETS_WARNING, path)
        return _skip(finished, SKIP_FINISHED)
    leftovers.remove_pending_setup()
    checked = answers.read_file(path)
    if checked.ok or os.path.lexists(path):
        logger.warning(SECRETS_WARNING, path)
    if not checked.ok:
        return _invalid(None, checked.problems)
    sha256 = answers_used.digest(checked.data)
    used = answers_used.find(path, sha256)
    if used is not None:
        return _skip(answers.mode_of(answers.parse(checked.data)[0]),
                     SKIP_USED.format(when=used.get("used_at") or "an earlier run"))
    values, problems = answers.load(checked.data, os.environ)
    mode = answers.mode_of(values)
    if problems:
        return _invalid(mode, problems)
    result = _apply(values, mode)
    if result.code == EXIT_SAVED:
        try:
            answers_used.record(path, sha256)
        except OSError as exc:
            logger.error("Setup was saved, but %s could not be recorded in %s (%s); setup is finished, so "
                         "the file is not applied again unless setup is reset", path, answers_used.used_path(), exc)
    return result


def _under_lock(path: Path) -> Result:
    setup_dir = settings_file.get_settings_dir() / settings_file.SETUP_SUBDIR
    try:
        ensure_owner_only_dir(setup_dir.parent)
        ensure_owner_only_dir(setup_dir)
    except OSError as exc:
        return _failed(None, f"The settings folder {setup_dir.parent} could not be used: {exc}")
    try:
        with file_lock(setup_dir / LOCK_NAME, timeout=0):
            problem = settings_file.setup_status()[1]
            return _locked(path) if problem is None else _failed(None, problem)
    except FileLockTimeoutError:
        return _failed(None, "Another unattended setup is running for this user.")
    except answers_used.UsedListError as exc:
        return _failed(None, str(exc))


def _run_logged(path: Path) -> Result:
    try:
        return _under_lock(path)
    finally:
        answers.drop_env(os.environ)  # whatever happened, no SETHLANS_SETUP_* name stays


def _log_result(path: Path, result: Result) -> None:
    if result.skipped:
        return
    if result.code == EXIT_SAVED:
        logger.info("Unattended setup from %s saved (mode %s)", path, result.mode)
        return
    for error in result.errors:
        logger.error("%s", error)
    logger.error("Unattended setup from %s not saved (exit %d)", path, result.code)


def run(raw_path: str, stdout=None) -> int:
    """Run unattended setup from the answers file ``raw_path``; print the result line; return the exit code."""
    stdout = sys.stdout if stdout is None else stdout
    path = Path(os.path.abspath(raw_path))
    try:
        logging_setup.configure(logging_setup.build_logging(logging_setup.UNATTENDED_LOG_FILE_NAME))
    except (OSError, ValueError) as exc:  # dictConfig wraps a handler's OSError in ValueError
        answers.drop_env(os.environ)
        result = _failed(None, f"Cannot open the unattended setup log: {exc}")
    else:
        logger.info("Unattended setup from %s", path)
        try:
            result = _run_logged(path)
        except Exception:  # noqa: BLE001 - one result line and exit 2 for anything unforeseen
            logger.exception("Unattended setup failed")
            result = _failed(None, "Unattended setup failed; see the unattended setup log.")
        _log_result(path, result)
    emit(stdout, result.code == EXIT_SAVED, result.mode, result.errors, result.skipped)
    return result.code

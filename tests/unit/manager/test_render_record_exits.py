# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Every place that takes a job out of RENDERING writes the render history (#885), found in the source.

The search is broad on purpose: each function of the manager app that sets a ``status`` that may be a job's, sets
fields by name, or deletes rows that may hold jobs, either calls the history **before** that write or stands in
``NO_RECORD`` with the reason.  A new one of either kind fails here until somebody has decided.

Only the first write and the first history call of a function are compared: a second way out added to a function that
already records is not noticed.
"""

import ast
from pathlib import Path

import pytest
from django.db.models import CASCADE
from rest_framework.mixins import DestroyModelMixin

from workers.models import Job
from workers.urls import router

WORKERS = Path(__file__).resolve().parents[3] / 'manager' / 'workers'
HELPERS = {'record_exits', 'lock_and_record_deleted'}

_NOT_A_RENDER = "a memory test, shot reading or sound job, no render"
_NEVER_RUNNING = "chooses only waiting or finished jobs"
_OTHER_ROWS = "writes or deletes rows of another kind, and no job goes with them"
_A_PARENT = "the status of a tiled job, animation, frame or version, not of a job"
NO_RECORD = {
    'parent_status.py:take_write_lock': "writes no row",
    'parent_status.py:_claim_assembly': _A_PARENT,
    'parent_status.py:_settle': _A_PARENT,
    'parent_status.py:_write': _A_PARENT,
    'serializers/assets.py:AssetSerializer.update': _OTHER_ROWS,
    'serializers/fixed_after_creation.py:FixedAfterCreationMixin.update': _OTHER_ROWS,
    'serializers/projects.py:ProjectSerializer.update': _OTHER_ROWS,
    'services/account_admin.py:reject_user': "a pending account owns nothing",
    'services/account_admin.py:delete_user': "the projects move to the acting admin first",
    'services/assembly_recovery.py:_claim_again': _A_PARENT,
    'services/assembly_recovery.py:fail_assembly._fail': _A_PARENT,
    'services/cancel_render.py:_end': _A_PARENT,
    'services/fits_nowhere.py:write_stops': _NEVER_RUNNING,
    'services/job_refusal.py:give_back': "sets the log and the time; requeue_uncounted ends the try",
    'services/machine_test_cancel.py:_apply': _NOT_A_RENDER,
    'services/pilot_result.py:_fail_pilot': _NOT_A_RENDER,
    'services/pilot_result.py:_store': _NOT_A_RENDER,
    'services/project_delete.py:delete_project': "refused while a job of the project renders",
    'services/requeue_files.py:clear_job_files': "clears the names of two files",
    'services/second_step/known_computers.py:remember': "writes and deletes remembered browsers, no job",
    'services/sequence_assembly.py:_retry': _OTHER_ROWS,
    'services/sequence_control.py:rerender_shot': _NEVER_RUNNING,
    'services/sequence_delete.py:delete_submission': "refused while a piece renders",
    'services/sequence_items.py:_whole_change': _OTHER_ROWS,
    'services/sequence_items.py:_reload_whole': _OTHER_ROWS,
    'services/sequence_shots_result.py:_store': _NOT_A_RENDER,
    'services/sequence_sound.py:_fail': _OTHER_ROWS,
    'services/sequence_sound.py:retry_sound': _NOT_A_RENDER,
    'services/sequence_sound_result.py:_record': _NOT_A_RENDER,
    'services/unused_ids.py:create_with_unused_id': "gives up a version or video row that was just made; no job exists yet",
    'services/worker_admin.py:_remove_in_transaction': "requeue_uncounted ends the tries of the worker first",
    'services/worker_locks.py:_WorkerLockToken.__call__': "no row at all",
    'services/worker_watch_cleanup.py:_prune_kinds': _OTHER_ROWS,
    'signal_helpers.py:_write_file_column': "writes the name of a file",
    'signals.py:cancel_targeted_pilots': _NOT_A_RENDER,
    'video_sequence.py:claim': _OTHER_ROWS,
    'video_sequence.py:fail_if_ours': _OTHER_ROWS,
    'video_sequence.py:_write_unfinished': _OTHER_ROWS,
    'video_sequence.py:record': _OTHER_ROWS,
    'video_startup.py:reset_stale': _OTHER_ROWS,
    'views/account_settings.py:account_settings_view': _OTHER_ROWS,
    'views/cascade_actions.py:CascadeChildActionsMixin._requeue_children': _NEVER_RUNNING,
    'views/client_tokens.py:_revoke': _OTHER_ROWS,
    'views/heartbeat.py:WorkerHeartbeatViewSet._handle_full_registration': _OTHER_ROWS,
    'views/heartbeat.py:WorkerHeartbeatViewSet._handle_heartbeat': _OTHER_ROWS,
    'views/job_worker_actions.py:JobWorkerActionsMixin.claim': "the way into RENDERING",
    'views/jobs.py:JobViewSet.requeue': _NEVER_RUNNING,
    'views/supported_versions.py:SupportedBlenderVersionViewSet._execute_removal': _OTHER_ROWS,
}
# Tables whose delete takes jobs along; their managers count as a job's.
_JOB_TREES = {'Job', 'Asset', 'Project', 'TiledJob', 'Animation', 'AnimationFrame', 'SequenceSubmission',
              'SequenceDiscovery'}


def _root(node):
    """The name a chain like ``Job.objects.filter(...)`` starts from."""
    while isinstance(node, (ast.Attribute, ast.Call, ast.Subscript)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else ''


def _of_another_enum(value):
    """``VideoStatus.DONE`` and the like; ``JobStatus`` and everything unknown count as a job's."""
    return isinstance(value, ast.Attribute) and _root(value) not in ('JobStatus', '') and _root(value)[0].isupper()


def _may_end_a_job(node):
    """Whether this node may write the status of jobs or delete some."""
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return any(isinstance(t, ast.Attribute) and t.attr == 'status' and _root(t) != 'self' for t in targets) \
            and not _of_another_enum(node.value)
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Name):
        return node.func.id == 'setattr' and _root(node.args[0]) != 'connection'
    if not isinstance(node.func, ast.Attribute):
        return False
    root = _root(node.func)
    if node.func.attr == 'delete':
        rows = not node.args and not node.keywords  # with arguments: a stored file
        return rows and (root in _JOB_TREES or not root[:1].isupper())
    if node.func.attr not in ('update', 'bulk_update') or (root[:1].isupper() and root != 'Job'):
        return False
    return any(k.arg is None or k.arg == 'status' and not _of_another_enum(k.value) for k in node.keywords)


def _functions():
    """``{place: (first line that may end a job, first line of a history call)}``; ``None`` where there is none."""
    found = {}

    def visit(node, path, scope, place):
        for child in ast.iter_child_nodes(node):
            inner, where = scope, place
            if isinstance(child, (ast.FunctionDef, ast.ClassDef)):
                inner = [*scope, child.name]
                where = f"{path}:{'.'.join(inner)}" if isinstance(child, ast.FunctionDef) else place
            lines = found.setdefault(where, [None, None])
            if _may_end_a_job(child):
                lines[0] = min(lines[0] or child.lineno, child.lineno)
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Name) and child.func.id in HELPERS:
                lines[1] = min(lines[1] or child.lineno, child.lineno)
            visit(child, path, inner, where)

    for source in sorted(WORKERS.rglob('*.py')):
        path = source.relative_to(WORKERS).as_posix()
        if not path.startswith('migrations/'):
            visit(ast.parse(source.read_text(encoding='utf-8')), path, [], f'{path}:')
    return {place: lines for place, lines in found.items() if lines[0]}


def test_every_way_out_of_rendering_writes_the_history_first():
    """#885: a new way out without a record fails here, and so does an exemption nobody needs any more."""
    writers = _functions()
    silent = {place for place, (write, record) in writers.items() if record is None or record > write}
    assert silent == set(NO_RECORD), (
        "Does this place take a job out of RENDERING?  Then call record_exits before the write; "
        f"if not, add it to NO_RECORD with the reason.  New: {sorted(silent - set(NO_RECORD))}; "
        f"no longer needed: {sorted(set(NO_RECORD) - silent)}")
    assert len(writers) > len(silent)


@pytest.mark.parametrize('code, ends', [
    ("job.status = JobStatus.QUEUED", True),
    ("row.status = VideoStatus.DONE", False),
    ("jobs.update(**fields)", True),
    ("Job.objects.filter(pk=1).update(status=new)", True),
    ("Job.objects.filter(pk=1).update(is_paused=True)", False),
    ("Notification.objects.update(status=new)", False),
    ("instance.delete()", True),
    ("storage.delete(name)", False),
])
def test_what_the_search_finds(code, ends):
    """#885: the search itself; one that finds nothing would pass every change."""
    assert any(_may_end_a_job(node) for node in ast.walk(ast.parse(code))) is ends


def _takes_jobs_along(model):
    """The job itself, or a row that a database cascade links to jobs."""
    return model is Job or any(relation.on_delete is CASCADE and _takes_jobs_along(relation.related_model)
                               for relation in model._meta.related_objects if relation.related_model is not model)


def test_no_delete_of_jobs_is_left_to_the_framework():
    """#885: a plain ``ModelViewSet`` deletes without a line of ours, so the search above could not see it."""
    plain = []
    deletable = set()
    for _prefix, view, _name in router.registry:
        model = getattr(getattr(view, 'queryset', None), 'model', None)
        if model is None or not hasattr(view, 'destroy') or not _takes_jobs_along(model):
            continue
        deletable.add(model.__name__)
        if view.destroy is DestroyModelMixin.destroy and view.perform_destroy is DestroyModelMixin.perform_destroy:
            plain.append(view.__name__)
    assert plain == []
    assert {'Job', 'TiledJob', 'Animation', 'Asset', 'Project'} <= deletable <= _JOB_TREES

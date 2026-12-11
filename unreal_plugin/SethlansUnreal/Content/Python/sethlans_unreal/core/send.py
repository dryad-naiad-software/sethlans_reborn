# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The child's ``send`` action: the steps of UP-SND-4, in order (UP-SND-4 to -7).

1. ``GET client-tokens/me/``; 2. ``GET sethlans-share/`` (empty or failing the UNC rules stops the send, E9);
3. the project (new: create, a taken name retried once with ``-<4 hex>``; existing: read, its ``unreal_sound``
read once); 4. the archive: the walk and the zip (UP-ZIP-3), or the existing zip checked and hashed
(UP-ZIP-5); 5. existing zip only: the project's assets, an equal one (path, hash, ``.uproject``) is reused;
6. the asset create (text parts only); 7. one submission per ticked job, the jobs without sound first.  Each
job's create is tried even after another fails; a 401 stops the send (``TokenRevoked``).

What a failure leaves behind is kept in ``ctx.result`` as it happens (UP-SND-6): the project, the zip, the asset
and each job's line.  ``OSError`` from the share and the writer become fixed texts: no local or share path is
ever put in the status.
"""

import dataclasses
import os

from . import payloads, preflight, project_walk, rules, zip_check, zip_writer
from .actions import BAD_REQUEST_TEXT, clear_stale, connect, fixed_io_texts, text_list, text_value
from .api import is_uuid
from .errors import AddonError, ApiError, Blocked, Cancelled, TokenRevoked
from .facts import ERROR

NAME_RANGE = (4, 40)
NO_JOBS_TEXT = preflight.TEXTS['UP-PF-E3']
NO_UPROJECT_TEXT = "The project's .uproject file was not found in the project folder."
NO_PROJECT_TEXT = "The chosen project was not found on the manager; refresh the project list."
NOTHING_SENT_TEXT = "No sequence render was created."


@dataclasses.dataclass(frozen=True)
class Plan:
    """The request's values, checked."""

    new_project: bool
    project_name: str
    project_id: str
    engine_build: str
    zip_mode: bool
    existing_zip: str
    share_folder: str
    upload_folder: str
    stem: str
    plugin_roots: tuple
    jobs: tuple


def parse(values):
    """The ``Plan`` of the request's values, or ``AddonError``."""
    modes = (text_value(values, 'project_mode'), text_value(values, 'archive_mode'))
    if modes[0] not in ('new', 'existing') or modes[1] not in ('zip', 'existing'):
        raise AddonError(BAD_REQUEST_TEXT)
    new = values['project_mode'] == 'new'
    name = text_value(values, 'project_name').strip()
    if new and not NAME_RANGE[0] <= len(name) <= NAME_RANGE[1]:
        raise AddonError(preflight.TEXTS['UP-PF-E12'])
    if not new and not is_uuid(values.get('project_id')):
        raise AddonError(BAD_REQUEST_TEXT)
    try:
        rules.parse_build(text_value(values, 'engine_build'))
        upload = rules.validate_share_relpath(text_value(values, 'upload_folder'), kind='dir')
    except ValueError:
        raise AddonError(BAD_REQUEST_TEXT) from None
    jobs = payloads.jobs_from_values(values.get('jobs'))
    if not jobs:
        raise AddonError(NO_JOBS_TEXT)
    return Plan(
        new, name, text_value(values, 'project_id'), values['engine_build'],
        text_value(values, 'archive_mode') == 'zip', text_value(values, 'existing_zip'),
        text_value(values, 'share_folder', empty=False), upload, text_value(values, 'open_stem', empty=False),
        tuple(text_list(values, 'plugin_roots')), jobs)


def _name_taken(exc):
    return exc.status == 400 and exc.text.startswith('name:')


def _create_named(create, build, name, limit):
    """``create(build(name))``; a 400 on ``name`` is tried once more with ``-<4 hex>`` added."""
    try:
        return create(build(name))
    except ApiError as exc:
        if not _name_taken(exc):
            raise
    return create(build(payloads.retry_name(name, limit)))


def _project(ctx, client, plan):
    """Step 3: the target project's row; a new one is created (and stays if a later step fails)."""
    if plan.new_project:
        ctx.stage('project', "creating the project…")
        row = _create_named(ctx.committed(client.create_project), lambda name: payloads.project_body(name, plan.engine_build),
                            plan.project_name, payloads.PROJECT_NAME_LIMIT)
    else:
        ctx.stage('project', "reading the project…")
        row = next((each for each in client.projects() if each['id'].lower() == plan.project_id.lower()), None)
        if row is None:
            raise AddonError(NO_PROJECT_TEXT)
    ctx.result['project'] = {'id': row['id'], 'name': row['name'], 'created': plan.new_project}
    ctx.result['sound_before'] = row['unreal_sound']
    return row


def _walk_zip(ctx, plan):
    with fixed_io_texts():
        walk = project_walk.walk(ctx.project_dir, plugin_roots=plan.plugin_roots, cancel=ctx.cancel_event)
    if walk.findings:
        ctx.set_findings(walk.findings)
        raise Blocked(walk.findings)
    uproject = f"{walk.folder_name}/{plan.stem}.uproject"
    try:
        rules.validate_uproject_relpath(uproject)
    except ValueError as exc:
        raise AddonError(preflight.TEXTS['UP-PF-E7'].format(reason=exc)) from None
    if not any(entry.arcname == uproject for entry in walk.entries):
        raise AddonError(NO_UPROJECT_TEXT)
    return walk, uproject


def _zip(ctx, plan):
    """Step 4, zip mode: ``(archive_path, uproject_path, sha256, zip stem)``."""
    walk, uproject = _walk_zip(ctx, plan)
    ctx.check_cancel()

    def progress(done, total):
        ctx.progress('zipping', payloads.progress_text("zipping", done, total), done, total)

    ctx.stage('zipping', "zipping…")
    with fixed_io_texts():
        written = zip_writer.write(walk, plan.share_folder, plan.upload_folder, plan.stem, cancel=ctx.cancel_event,
                                   progress=progress, on_part=ctx.set_partial)
    ctx.result['zip'] = {'archive_path': written.archive_path, 'size': written.size}
    return written.archive_path, uproject, written.sha256, written.file_name[:-len('.zip')]


def _existing(ctx, plan):
    """Step 4, existing zip: checked and hashed; ``(archive_path, uproject_path, sha256, zip stem)``."""

    def progress(done, total):
        ctx.progress('hashing', payloads.progress_text("hashing", done, total), done, total)

    ctx.stage('hashing', "hashing…")
    with fixed_io_texts():
        checked = zip_check.check(plan.existing_zip, plan.share_folder, plan.stem, plan.jobs, hash_file=True,
                                  cancel=ctx.cancel_event, progress=progress)
    ctx.set_findings(checked.findings)
    if any(each.level == ERROR for each in checked.findings):
        raise Blocked(checked.findings)
    try:
        relative = os.path.relpath(plan.existing_zip, plan.share_folder).replace(os.sep, '/')  # ValueError: another drive
        archive_path = rules.validate_share_relpath(relative, kind='file', suffix='.zip')
    except ValueError:
        raise AddonError(preflight.TEXTS['UP-PF-E11'].format(folder=plan.share_folder)) from None
    return archive_path, checked.uproject_path, checked.sha256, os.path.basename(plan.existing_zip)[:-len('.zip')]


def _asset(ctx, client, plan, project, archive):
    """Steps 5 and 6: an equal asset is reused (existing zip only), else the asset is created."""
    archive_path, uproject_path, sha256, zip_stem = archive
    name = payloads.asset_name(zip_stem, sha256, not plan.zip_mode)
    if not plan.zip_mode:
        ctx.stage('asset', "looking for the zip's asset…")
        for row in client.assets(project['id']):
            if (row['archive_path'], row['archive_sha256'], row['uproject_path']) == (archive_path, sha256, uproject_path):
                ctx.result['asset'] = {'id': row['id'], 'reused': True}
                return row['id']
    ctx.check_cancel()
    ctx.stage('asset', "creating the asset…")
    row = _create_named(ctx.committed(client.create_asset),
                        lambda each: payloads.asset_fields(project['id'], each, archive_path, uproject_path, sha256),
                        name, payloads.ASSET_NAME_LIMIT)
    ctx.result['asset'] = {'id': row['id'], 'reused': False}
    return row['id']


def _one(ctx, client, asset_id, job, project_sound):
    """One job's create: its result dictionary (a refusal is that job's line; 401 and cancel go up)."""
    sound, reason = payloads.job_sound(job, project_sound)
    try:
        row = ctx.committed(client.create_submission)(payloads.submission_body(asset_id, job, sound))
    except (TokenRevoked, Cancelled):
        raise
    except AddonError as exc:
        return {'name': job.name, 'ok': False, 'error': exc.text}
    return {'name': job.name, 'ok': True, 'id': row['id'], 'version': row['version'], 'status': row['status'],
            'sound': sound, 'reason': reason}


def _submit(ctx, client, plan, asset_id):
    """Step 7: every ticked job, the jobs without sound first; the lines are kept as they come."""
    before = ctx.result['sound_before']
    results = ctx.result['jobs'] = []
    ordered = payloads.job_order(plan.jobs)
    try:
        for number, job in enumerate(ordered, 1):
            ctx.check_cancel()
            ctx.stage('submitting', f"creating sequence render {number} of {len(ordered)}…")
            results.append(_one(ctx, client, asset_id, job, before))
    finally:
        after = payloads.final_sound(results, before)
        ctx.result['sound_after'] = after
        ctx.result['lines'] = payloads.result_lines(results, ctx.result['project']['name'], before, after)
    if not any(each['ok'] for each in results):
        raise AddonError(NOTHING_SENT_TEXT)


def _check_share_root(root):
    try:
        rules.validate_unc_dir(root)
    except ValueError:
        raise AddonError(preflight.TEXTS['UP-PF-E9']) from None


def run_send(ctx, values):
    """The whole send; the result holds what was made and the lines of UP-UI-6 (``ctx.result``)."""
    plan = parse(values)
    client, connection = connect(ctx)
    ctx.result['manager_url'] = connection.manager_url
    ctx.stage('connection', "checking the connection…")
    client.me()
    ctx.stage('share', "reading the share setting…")
    _check_share_root(client.share_root())
    clear_stale(ctx, plan.share_folder)
    project = _project(ctx, client, plan)
    ctx.check_cancel()
    archive = _zip(ctx, plan) if plan.zip_mode else _existing(ctx, plan)
    ctx.check_cancel()
    asset_id = _asset(ctx, client, plan, project, archive)
    _submit(ctx, client, plan, asset_id)
    return ctx.result

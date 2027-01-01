# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The send task: pack, project, upload, job (BA-UP-1, BA-PK-1).

``run_send(ctx, facts, plan, connection)`` runs in the task thread
(``TaskSlot.start('send', run_send, ...)``) after ``preflight.evaluate``
found no error and the user accepted the warnings.  Steps:

1. pack a copy in a child Blender; PF-E12, PF-E11, PF-E10 stop here;
   when leftovers lie in the project folder, zip them with the copy
   (BA-ZIP); PF-E10 then applies to the zip;
2. ask the manager whether a file of this size may come (its reason stops
   the send here; asked again after a wait for **Send anyway**), then
   create the project when *New* is chosen (posts ``("project", ...)``,
   so a later failure leaves the panel on that project);
3. PF-E13 for the new project stops here, before any upload; otherwise
   new leftovers (PF-W6), files the zip left out (PF-W2) or PF-W9 post
   ``("findings", ...)`` and wait for **Send anyway** or Cancel;
4. upload the packed copy, or the zip (``scene.zip`` with ``blend_path``);
5. create the job or the animation.

The work folder is removed when the task ends, whatever the outcome; while
the send waits on findings or uploads, the folder is touched every minute,
so ``clean_outbox`` in another Blender never takes it for a leftover.
"""

import dataclasses
import functools
import os
import re
import time

from . import pack_child, payloads, preflight, zip_package
from .api import Client
from .errors import AddonError, ApiError, Blocked, Cancelled, clean_text
from .facts import PROJECT_NEW, WARNING
from .task import KEEPALIVE_INTERVAL

PACK_STAGE = "Packing a copy…"
PROJECT_STAGE = "Creating the project…"
UPLOAD_STAGE = "Uploading…"
ZIP_STAGE = "Zipping the project folder…"
JOB_STAGE = "Creating the job…"
NOT_CREATED_TEXT = "The scene was uploaded but the job was not created: {reason}"
CANCELLED_AFTER_UPLOAD = "Cancelled. The scene was uploaded but the job was not created."
_UNITS = ((1024 ** 3, "GB"), (1024 ** 2, "MB"), (1024, "KB"))
PROJECT_NAME_CHARS = 64
UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def is_project_id(value):
    """``True`` for a UUID-shaped string (a project's id goes into a URL and a form field)."""
    return isinstance(value, str) and UUID_RE.fullmatch(value) is not None


def _size_unit(total):
    for size, unit in _UNITS:
        if total >= size:
            return size, unit
    return 1, "bytes"


def upload_text(done, total):
    """``Uploading 42 % (1.2 of 2.9 GB)`` for the progress bar (BA-UI-5)."""
    size, unit = _size_unit(total)
    percent = int(done * 100 / total) if total else 100
    if size == 1:
        return f"Uploading {percent} % ({done} of {total} {unit})"
    return f"Uploading {percent} % ({done / size:.1f} of {total / size:.1f} {unit})"


def project_summary(data):
    """``{"id", "name", "series"}`` of a project answer; ``series`` is ``(major, minor)`` or ``None``."""
    details = data.get('blender_version_details') if isinstance(data, dict) else None
    series = None
    if isinstance(details, dict) and isinstance(details.get('major'), int) and isinstance(details.get('minor'), int):
        series = (details['major'], details['minor'])
    name = data.get('name') if isinstance(data, dict) else None
    name = clean_text(name, PROJECT_NAME_CHARS) if isinstance(name, str) else ''
    return {'id': data.get('id') if isinstance(data, dict) else None, 'name': name, 'series': series}


class _Keepalive:
    """Touches the work folder at most once a ``KEEPALIVE_INTERVAL`` (during the upload)."""

    def __init__(self, workdir, clock=time.monotonic):
        self._workdir = workdir
        self._clock = clock
        self._last = clock()

    def __call__(self):
        now = self._clock()
        if now - self._last >= KEEPALIVE_INTERVAL:
            self._last = now
            pack_child.touch_workdir(self._workdir)


def _pack(ctx, plan, workdir):
    """Run the child and check its result; ``(report, packed size)``."""
    out_blend, report_path, log_path = pack_child.workdir_files(workdir)
    argv = pack_child.child_argv(plan.binary_path, plan.blend_path, plan.pack_script,
                                 out_blend, report_path, plan.store_folder)
    try:
        code = pack_child.run_child(argv, log_path, ctx.cancel_event, on_start=ctx.set_child)
    finally:
        ctx.set_child(None)
    ctx.check_cancel()
    if code != 0:
        raise pack_child.exit_failure(code, log_path)
    report = pack_child.read_report(report_path)
    size = None if report['refused'] else pack_child.check_output(out_blend)
    return report, size


@dataclasses.dataclass(frozen=True)
class Upload:
    """The file to upload: its path, its name, its size, ``blend_path`` for a zip (else ``None``)."""

    path: str
    file_name: str
    size: int
    blend_path: str | None
    selection: zip_package.Selection


def _package(ctx, report, size, facts, plan, workdir, keepalive):
    """The packed copy alone, or the zip of the project folder when leftovers lie in it (BA-ZIP-1)."""
    out_blend = pack_child.workdir_files(workdir)[0]
    selection = zip_package.select(report['leftover'], plan.blend_path, plan.store_folder, size, ctx.cancel_event)
    if not selection.use_zip:
        return Upload(out_blend, payloads.upload_file_name(plan.blend_path), size, None, selection)
    zip_path = os.path.join(workdir, payloads.ZIP_FILE_NAME)
    least = zip_package.least_size(selection, size)
    if least > preflight.MAX_SCENE_BYTES:  # PF-E10 without writing a zip the manager would refuse
        return Upload(zip_path, payloads.ZIP_FILE_NAME, least, selection.blend_arcname, selection)
    ctx.stage(ZIP_STAGE)

    def progress(done, total):
        ctx.stage_percent(ZIP_STAGE, done, total)
        keepalive()

    zip_size = zip_package.build(selection, out_blend, size, zip_path, ctx.cancel_event, progress)
    return Upload(zip_path, payloads.ZIP_FILE_NAME, zip_size, selection.blend_arcname, selection)


def _after_package(ctx, report, size, facts, plan, workdir):
    """Pack errors stop here; then the upload and the findings after packing (and zipping)."""
    _stop_on_errors(ctx, [f for f in preflight.pack_findings(report, size, facts, plan) if f.level != WARNING])
    ctx.check_cancel()
    upload = _package(ctx, report, size, facts, plan, workdir, _Keepalive(workdir))
    found = preflight.pack_findings(report, upload.size, facts, plan, upload.selection.handled,
                                    upload.blend_path is not None)
    return upload, found + preflight.zip_findings(upload.selection, facts, report['truncated'])


def _stop_on_errors(ctx, findings):
    """Post the findings and stop the send when any of them is an error."""
    if preflight.has_errors(findings):
        ctx.post('findings', findings)
        raise Blocked(findings)


def _pause_on_warnings(ctx, warnings, workdir):
    """Post the warnings and wait for **Send anyway** (or Cancel), keeping the work folder fresh."""
    ctx.post('findings', warnings)
    ctx.wait_for_resume(functools.partial(pack_child.touch_workdir, workdir), KEEPALIVE_INTERVAL)
    pack_child.touch_workdir(workdir)


def _project(ctx, client, plan):
    """The target project's ``{"id", "name", "series"}``; a new one is created here (steps 2 and 3)."""
    if plan.project_mode != PROJECT_NEW:
        if not is_project_id(plan.project_id):
            raise AddonError("The chosen project's id is not valid; refresh the project list.")
        return {'id': plan.project_id, 'name': plan.project_name, 'series': plan.project_series}
    ctx.stage(PROJECT_STAGE)
    project = project_summary(client.create_project(payloads.project_body(plan)))
    if not is_project_id(project['id']):
        raise ApiError("The manager's answer has no valid project id.")
    ctx.post('project', project)
    return project


def _render(ctx, client, facts, plan, project, asset_id):
    """Step 5: create the job or the animation; its answer."""
    ctx.stage(JOB_STAGE)
    kind, body = payloads.render_request(plan, facts, asset_id, project['id'])
    try:
        ctx.check_cancel()
        create = client.create_animation if kind == 'animation' else client.create_job
        return kind, create(body)
    except Cancelled:
        raise Cancelled(CANCELLED_AFTER_UPLOAD) from None
    except ApiError as exc:
        raise ApiError(NOT_CREATED_TEXT.format(reason=exc.text), exc.status) from None


def run_send(ctx, facts, plan, connection):
    """The whole send; the ``done`` result: project, job and the project page's address."""
    ctx.secrets.append(connection.token)
    ctx.store_folder = plan.store_folder
    client = Client(connection.manager_url, connection.fingerprint, connection.token, ctx.cancel_event)
    ctx.add_abort(client.abort)
    try:
        workdir = pack_child.make_workdir(plan.store_folder)
    except OSError as exc:
        ctx.remove_abort(client.abort)
        raise AddonError(f"The work folder for the packed copy could not be made: {exc.strerror or exc}") from None
    try:
        ctx.stage(PACK_STAGE)
        report, size = _pack(ctx, plan, workdir)
        upload, after_pack = _after_package(ctx, report, size, facts, plan, workdir)
        _stop_on_errors(ctx, after_pack)
        ctx.check_cancel()
        client.check_upload(upload.size)
        project = _project(ctx, client, plan)
        found = after_pack
        if plan.project_mode == PROJECT_NEW:
            found = found + preflight.version_findings(facts.blender_version, facts.engine, project['series'])
        _stop_on_errors(ctx, found)
        warnings = [f for f in found if f.level == WARNING]
        if warnings:
            _pause_on_warnings(ctx, warnings, workdir)
            client.check_upload(upload.size)
        ctx.check_cancel()
        ctx.stage(UPLOAD_STAGE)
        keepalive = _Keepalive(workdir)

        def progress(done, total):
            ctx.progress(done, total)
            keepalive()

        asset = client.upload_scene(project['id'], payloads.asset_name(plan.blend_path), upload.path,
                                    upload.file_name, progress, upload.blend_path)
        asset_id = asset.get('id') if isinstance(asset, dict) else None
        if asset_id is None:
            raise ApiError("The manager's answer has no scene id.")
        kind, created = _render(ctx, client, facts, plan, project, asset_id)
    finally:
        ctx.remove_abort(client.abort)
        pack_child.remove_workdir(workdir)
    return {
        'kind': kind,
        'job_id': created.get('id') if isinstance(created, dict) else None,
        'job_name': plan.job_name.strip(),
        'project_id': project['id'],
        'project_name': project['name'],
        'url': f"{connection.manager_url}/projects/{project['id']}",
    }

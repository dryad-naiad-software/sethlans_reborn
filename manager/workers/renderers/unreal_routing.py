# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unreal routing: the worker-poll filter, the claim check and the R8 routing
note (Unreal foundation FR-RT-2..5, FR-RT-9, FR-MS-5; per-machine memory
test FR-MT-T-1, FR-MT-U-2).

A worker gets an Unreal job only when the job's exact engine build is one
the worker reports as supported **and** the worker reports the manager's
Sethlans share (``shares_match``) as reachable. The claim enforces this;
the poll excludes what the claim would refuse and the manager can know,
so the oldest Unreal job never blocks a worker's queue with a 409 on
every cycle (head-of-line).
"""

from django.db.models import Q
from rest_framework.authtoken.models import Token
from rest_framework.exceptions import ValidationError

from shared.unreal.builds import is_supported
from shared.unreal.unc import shares_match

from ..card_hold_rules import HOLD_NOTE, not_held_q, waits_for_admin
from ..constants import Renderer, UnrealKind
from ..models import FailureKind, JobStatus
from ..models.accounts import AccountApproval
from ..models.workers import reported_unreal_builds, reports_share_reachable
from ..services.sethlans_share import configured_share
from .unreal_machine import machine_poll_q, refused_assets
from .unreal_measured import measured_claim_rejection
from .unreal_sequence import CANCELED_VERSION_MESSAGE, skips_measured_gate, version_canceled
from .unreal_shot_system import split_shot_rejection

MAX_POLL_BUILDS = 10
SHARE_UNSET_MESSAGE = "The Sethlans share is not configured."
SHARE_MISMATCH_MESSAGE = "Worker's Sethlans share does not match the manager's setting."
SHARE_UNREACHABLE_MESSAGE = "Worker does not report the Sethlans share as reachable."


def _no_jobs():
    return Q(pk__in=[])


def parse_poll_builds(params):
    """Return the requested ``unreal_builds`` set (FR-RT-2).

    Raises:
        rest_framework.exceptions.ValidationError: missing, more than
            ``MAX_POLL_BUILDS``, or a value that is not a supported build.
    """
    raw = params.get('unreal_builds') or ''
    builds = [b.strip() for b in raw.split(',') if b.strip()]
    if not builds:
        raise ValidationError("unreal_builds is required when renderers includes UNREAL.")
    if len(builds) > MAX_POLL_BUILDS:
        raise ValidationError(f"Maximum {MAX_POLL_BUILDS} unreal_builds allowed.")
    for build in builds:
        if not is_supported(build):
            raise ValidationError(f"Invalid unreal_builds value: {build[:40]}")
    return set(builds)


def owner_may_send_q():
    """UR-DO-4: no queued Unreal job of an owner without the tick is offered (a withdrawn tick holds the work).

    This is the poll's SQL copy of the tick rule (``roles.may_send_unreal``), written as SQL because the poll
    filters rows instead of judging one user.  Deactivating an account does not hold its queued work (an admin
    pauses or cancels it), so unlike the role function this ignores ``is_active``.  A project with no owner is
    the admins'; an admin owner needs no tick; a person owner needs the tick and an approved account.
    """
    project = 'asset__project__owner'
    admin = Q(**{f'{project}__is_staff': True})
    person = Q(**{f'{project}__account__approval': AccountApproval.APPROVED,
                  f'{project}__account__may_send_unreal': True})
    return Q(**{f'{project}__isnull': True}) | admin | person


def unreal_poll_q(params, worker):
    """The Unreal part of a worker poll (FR-RT-3, FR-MS-5).

    No Unreal job is offered when the manager's share is unset, or, for a
    worker caller, when its stored capabilities do not report that share
    reachable or report none of the requested builds; the build filter is
    narrowed to the builds the worker reports.  A non-worker caller
    (``worker is None``) gets only the share-unset rule.  The kinds then
    follow ``unreal_machine.machine_poll_q`` (FR-MT-T-1): a worker gets
    render and audio jobs only of keys it has a ``fits`` result for, and
    only its own pilots; a worker without a live card reading gets only
    ``shots`` jobs.  Nothing of an asset the worker refuses until its
    restart is offered, and of a version on hold only its ``shots`` jobs (#785).
    """
    builds = parse_poll_builds(params)
    share = configured_share()
    if not share:
        return _no_jobs()
    if worker is not None:
        caps = worker.unreal_capabilities
        if not reports_share_reachable(caps, share):
            return _no_jobs()
        builds &= reported_unreal_builds(caps)
        if not builds:
            return _no_jobs()
    offered = Q(renderer=Renderer.UNREAL, engine_build__in=sorted(builds)) & machine_poll_q(worker)
    offered &= owner_may_send_q() & not_held_q()
    refused = () if worker is None else refused_assets(worker)
    return offered & ~Q(asset_id__in=refused) if refused else offered


def unreal_claim_rejection(worker, job):
    """Return why ``worker`` may not claim the Unreal ``job``, or ``None`` (FR-RT-4, FR-MS-5).

    The hold of its version (#785) is read without a lock, like a project's pause: a claim that read it before
    it was set still starts.
    """
    if waits_for_admin(job):
        return HOLD_NOTE
    if not worker.has_unreal_build(job.engine_build):
        return f"Worker does not report Unreal Engine build {job.engine_build}."
    share = configured_share()
    if not share:
        return SHARE_UNSET_MESSAGE
    caps = worker.unreal_capabilities if isinstance(worker.unreal_capabilities, dict) else {}
    if not shares_match(caps.get('share', ''), share):
        return SHARE_MISMATCH_MESSAGE
    if not reports_share_reachable(caps, share):
        return SHARE_UNREACHABLE_MESSAGE
    if version_canceled(job):
        return CANCELED_VERSION_MESSAGE
    if skips_measured_gate(job):
        return None
    # Last: it takes the version's lock (Job, Worker, SequenceSubmission) for a piece of a split shot.
    return measured_claim_rejection(worker, job) or split_shot_rejection(worker, job)


def is_worker_request(request):
    """A worker-token request (``IsWorker``'s test).

    Checking ``request.auth`` first costs a session (dashboard) request no
    ``worker_profile`` query; worker users have no usable password, so they
    only ever authenticate with their token.
    """
    return isinstance(request.auth, Token) and hasattr(request.user, 'worker_profile')


def unreal_routing_note(job, context):
    """Why a QUEUED Unreal job is not being picked up, or ``None`` (FR-RT-9, FR-MT-U-2).

    Reads the response's machine cache (``services/machine_rows.py``): the
    share and the active workers once per response, the current records of
    the response's keys in one query when a memory part is needed.
    """
    if job.status != JobStatus.QUEUED:
        return None
    request = context.get('request')
    if request is not None and is_worker_request(request):
        return None
    if waits_for_admin(job):
        return HOLD_NOTE
    # Imported here: services import the renderer registry.
    from ..services.machine_rows import machine_cache
    cache = machine_cache(context)
    build = job.engine_build
    if not cache.share:
        return SHARE_UNSET_MESSAGE
    online_builds, reachable = cache.routing_builds()
    if build not in online_builds:
        return f"No online worker reports Unreal Engine build {build}."
    if build not in reachable:
        return (
            f"No online worker with Unreal Engine build {build} is configured "
            "with the manager's Sethlans share and reports it reachable."
        )
    return _memory_note(job, cache)


def _memory_note(job, cache):
    """The key part: none for pilots, for ``shots`` (no memory need) only that every machine refuses the project.

    Otherwise the machines' states.

    An audio job reads its submission's piece key.  No farm-wide
    memory estimate: whether a render fits is each machine's own result.
    A render that filled a graphics card says so first (#788).
    """
    if job.unreal_kind == UnrealKind.PILOT:
        return None
    if job.unreal_kind != UnrealKind.RENDER:
        rows = list(job.failures.all())
        if any(row.kind == FailureKind.REFUSED for row in rows):
            return _refused_note(job, cache, rows)
    if skips_measured_gate(job):
        return cache.ungated_note(job.engine_build, job.asset_id)
    note = cache.memory_note(_note_key(job), job.engine_build, job.asset.project_id)
    if note and any(row.kind == FailureKind.CARD_FULL for row in job.failures.all()):
        from ..services.job_refusal import CARD_FULL_NOTE
        return f"{CARD_FULL_NOTE} {note}"
    return note


def _note_key(job):
    from ..serializers.machine_results import key_target
    return job.asset_id, key_target(job)


def _refused_note(job, cache, rows):
    """The note of a sound or shots job a machine refused: the reason, unless another online machine can take it.

    Names no machine: persons read it.
    """
    from ..services.job_refusal import refusal_reason, refused_message
    without = frozenset(row.worker_id for row in rows)
    if skips_measured_gate(job):
        waits_for = cache.ungated_note(job.engine_build, job.asset_id, without)
    else:
        waits_for = cache.memory_note(_note_key(job), job.engine_build, job.asset.project_id, without=without)
    return None if waits_for is None else f"{refused_message(refusal_reason(rows))} {waits_for}"

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from shared.unreal.unc import shares_match

from ..constants import WorkerStatus
from ..constants_unreal import UNREAL_SYSTEMS
from ..constants_worker import WorkerApproval, WorkerHold


def reported_unreal_system(caps) -> str:
    """Return the operating system a capabilities dict reports for Unreal, ``''`` when it does not say."""
    system = caps.get('system') if isinstance(caps, dict) else None
    return system if isinstance(system, str) and system in UNREAL_SYSTEMS else ''


def reported_unreal_builds(caps) -> frozenset:
    """Return the supported Unreal builds a capabilities dict reports (FR-RT-5).

    Empty unless ``caps['enabled'] is True`` and the report names its
    operating system; otherwise the ``build`` of every ``installs`` entry
    whose ``supported is True``.  The poll, the claim check, the pairs and
    the routing note all use this, so their semantics cannot drift.
    """
    if not isinstance(caps, dict) or caps.get('enabled') is not True or not reported_unreal_system(caps):
        return frozenset()
    installs = caps.get('installs')
    if not isinstance(installs, list):
        return frozenset()
    return frozenset(
        install['build'] for install in installs
        if isinstance(install, dict) and install.get('supported') is True
        and isinstance(install.get('build'), str)
    )


def reports_share_reachable(caps, share) -> bool:
    """Return whether a worker reports the manager's share as reachable (FR-RT-5).

    True only when ``caps`` is enabled, reports ``share_reachable is
    True``, and its ``share`` (the share the **worker** is configured
    with) equals the manager's ``share`` under ``shares_match``.
    """
    return (
        isinstance(caps, dict)
        and caps.get('enabled') is True
        and caps.get('share_reachable') is True
        and shares_match(caps.get('share', ''), share)
    )


class Worker(models.Model):
    """
    Represents a single rendering machine in the distributed system.
    """
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='worker_profile',
    )
    # What the computer reports; information only, not unique (WM-NM-2).
    hostname = models.CharField(max_length=255)
    # The record's id on the API and in the web app (WM-NM-1); the pk stays
    # for foreign keys.  ``name`` is the label shown everywhere, unique
    # case-insensitively through ``name_key`` (WM-NM-3).
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=63)
    name_key = models.CharField(max_length=63, unique=True, editable=False)
    name_request_seq = models.PositiveBigIntegerField(default=0, editable=False)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    os = models.CharField(max_length=100, blank=True, default='')
    last_seen = models.DateTimeField(auto_now=True)
    is_active = models.BooleanField(default=True)
    available_tools = models.JSONField(default=dict, blank=True)
    ui_url = models.URLField(max_length=255, null=True, blank=True)
    cpu_name = models.CharField(max_length=255, blank=True, default='')
    gpu_name = models.CharField(max_length=255, blank=True, default='')
    status = models.CharField(
        max_length=20,
        choices=WorkerStatus.choices,
        default=WorkerStatus.OFFLINE,
    )
    schedule_config = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Informational: worker's local claim_window schedule, "
            "reported via heartbeat."
        ),
    )
    ui_cert_fingerprint = models.CharField(
        max_length=64,
        blank=True,
        default='',
        help_text=(
            "Self-reported SHA-256 fingerprint of the worker's UI "
            "TLS certificate. NOT verified by the manager -- do not "
            "use for security-critical decisions."
        ),
    )
    unreal_capabilities = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Self-reported Unreal Engine capabilities (installs, configured "
            "Sethlans share, reachability). NOT verified by the manager -- "
            "used for routing only."
        ),
    )
    # The last heartbeat that reported the share reachable and a measured card (#751); never cleared, not in the API.
    unreal_ready_at = models.DateTimeField(null=True, blank=True, editable=False)
    gpu_memory = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Self-reported per-GPU memory reading. NOT verified by the "
            "manager -- for visibility and the routing note only."
        ),
    )
    card_status = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Self-reported graphics card report (choice, card states, alerts, "
            "notices, warnings). Self-reported, not verified by the manager -- "
            "for display only."
        ),
    )
    card_alert_dismissals = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "Ids of card alerts dismissed on the manager, delivered to the "
            "worker in each heartbeat answer. Written by admins through the "
            "dismiss action, only under the row lock."
        ),
    )
    # Card choice from the manager (worker card selection FR-CM-9):
    # written only under the row lock.  ``card_choice_issued`` is
    # never exposed through the API, like ``boot_id``.
    card_choice_request = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "The pending graphics card change for this worker, {} when none. "
            "Written by admins through the card-choice action."
        ),
    )
    card_choice_issued = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "The last 8 card changes issued to this worker (id, requested_by, "
            "requested_at), newest last. Written by admins through the "
            "card-choice action. Not exposed through the API."
        ),
    )
    card_choice_outcome = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "The last accepted outcome of a card change. Self-reported by the "
            "worker, not verified."
        ),
    )
    boot_id = models.CharField(
        max_length=32,
        blank=True,
        default='',
        help_text=(
            "Id of the worker process that last registered (boot-time "
            "reconciliation). Not exposed through the API."
        ),
    )
    blender_platform = models.CharField(
        max_length=20,
        blank=True,
        default='',
        help_text=(
            "Blender platform id reported at full registration (e.g. "
            "'linux-x64'), '' when unknown. Self-reported; decides which "
            "Blender builds the manager keeps."
        ),
    )

    software_version = models.CharField(
        max_length=32,
        blank=True,
        default='',
        help_text="Sethlans version the worker reported in its heartbeat, '' when unknown. Self-reported.",
    )

    # Approval, disable, offline and identity state (WM-ST-1).  Written only
    # by the writers WM-ST-2 lists, never with ``last_seen`` (WM-ST-4).
    approval = models.CharField(
        max_length=10, choices=WorkerApproval.choices, default=WorkerApproval.PENDING,
    )
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    disabled_at = models.DateTimeField(null=True, blank=True)
    disabled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+',
    )
    offline_since = models.DateTimeField(null=True, blank=True)
    machine_id_hash = models.CharField(
        max_length=64, null=True, blank=True, unique=True, editable=False,
        help_text="Lowercase hex SHA-256 of the worker's machine id; never '' and never serialized.",
    )
    enroll_ip = models.GenericIPAddressField(null=True, blank=True)
    first_ip = models.GenericIPAddressField(null=True, blank=True, editable=False)
    hold = models.CharField(max_length=20, choices=WorkerHold.choices, null=True, blank=True)
    first_seen = models.DateTimeField(default=timezone.now, editable=False)
    # True for the row the manager's own first start made or matched for the local worker.
    set_up_with_manager = models.BooleanField(default=False, editable=False)

    # Blender benchmark (BM-15, BM-19): the live compute settings signature the worker reports in each
    # heartbeat ('' until it does), and the counter a "Run again" raises.
    benchmark_settings_sig = models.CharField(max_length=64, blank=True, default='', editable=False)
    benchmark_epoch = models.PositiveIntegerField(default=0, editable=False)
    # What the last heartbeat said: whether the machine sends its log when an admin asks (#895).
    can_send_log = models.BooleanField(default=False, editable=False)

    def has_blender_version(self, version_str):
        """Check if this worker has a specific Blender version installed."""
        blender_list = (self.available_tools or {}).get('blender', [])
        return version_str in blender_list

    def has_unreal_build(self, build):
        """Check if this worker reports a supported Unreal Engine ``build``."""
        return build in reported_unreal_builds(self.unreal_capabilities)

    def save(self, *args, **kwargs):
        """Give a new row without a name one made from its hostname (WM-NM-4).

        Enrollment names its rows itself; this keeps every other insert
        (the admin, tests) valid.  ``name_key`` is written with ``name``,
        also in an ``update_fields`` save that names ``name``.

        Raises:
            ValueError: a new row has no name and none is free.
        """
        from ..services.worker_names import free_name, name_from_hostname, name_key
        if self._state.adding and not self.name:
            self.name = free_name(name_from_hostname(self.hostname), type(self).objects)
            if self.name is None:
                raise ValueError("No free worker name for this hostname; give the worker a name.")
        if self._state.adding or 'name' in (kwargs.get('update_fields') or ()):
            self.name_key = name_key(self.name)
            fields = kwargs.get('update_fields')
            if fields is not None and 'name_key' not in fields:
                kwargs['update_fields'] = [*fields, 'name_key']
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name

    class Meta:
        ordering = ['name_key']

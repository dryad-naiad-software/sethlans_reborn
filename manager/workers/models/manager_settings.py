# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``ManagerSettings`` singleton model.

Holds runtime-mutable manager identity and credentials that must persist
across restarts but that must not live in the INI file (rotation must
be writable without a server restart).  Only one row may ever exist —
``id`` is constrained to ``1`` at the database level and ``save()``
forces ``pk=1`` to block the "forgot to use ``get_or_create``" foot-gun.

Seeded in migration ``0017_managersettings.py`` with a freshly-generated
Crockford base32 enrollment key and a UUID4 manager_id.  The migration
is self-contained — it does NOT import ``workers.enrollment_key`` so
future refactors of that module do not break old migrations.
"""

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from shared.unreal.unc import validate_unc_dir


def validate_canonical_unc_root(value):
    """Accept ``''`` or a Sethlans share root in canonical UNC form.

    Unreal foundation spec FR-MS-1: the value must pass
    ``shared.unreal.unc.validate_unc_dir`` **and** equal its ``.canonical``
    form (lowercase host, single ``\\`` separators, no trailing ``\\``).
    The migration references this function by import path.

    Raises:
        ValidationError: *value* is not ``''`` and not a canonical root.
    """
    if value == '':
        return
    try:
        root = validate_unc_dir(value)
    except ValueError as exc:
        raise ValidationError(str(exc), code='sethlans_share_invalid') from None
    if root.canonical != value:
        raise ValidationError(
            f"Store the Sethlans share in canonical form: {root.canonical!r}.",
            code='sethlans_share_not_canonical',
        )


class ManagerSettings(models.Model):
    """Singleton row holding runtime-mutable manager settings.

    Always has ``pk=1``.  Never create additional rows.  Every writer must
    save with ``update_fields`` so a key rotation and a share change cannot
    overwrite each other.
    """

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    manager_id = models.CharField(max_length=36)
    enrollment_key = models.CharField(max_length=16)
    enrollment_key_updated_at = models.DateTimeField(auto_now=True)
    sethlans_share = models.CharField(
        max_length=1024,
        blank=True,
        default='',
        validators=[validate_canonical_unc_root],
        help_text=(
            "The farm's Sethlans share root in canonical UNC form, or '' when "
            "not configured. The manager's own value: never sent to workers."
        ),
    )
    first_admin_applied = models.CharField(
        max_length=64,
        blank=True,
        default='',
        help_text=(
            "SHA-256 hex digest of the [first_admin] password hash the first "
            "start last applied, '' when none. Never the hash itself."
        ),
    )
    enrollment_key_notice_dismissed = models.BooleanField(
        default=False,
        help_text=(
            "True once an administrator dismissed the one-time dashboard "
            "notice that shows the enrollment key (setup-rebuild FR-WZ-9). "
            "A key rotation does not reset it."
        ),
    )

    signup_enabled = models.BooleanField(
        default=False, db_default=False,
        help_text="People may ask for an account on the sign-up page (UR-MG-6). Off on a new install.",
    )
    signup_needs_approval = models.BooleanField(
        default=True, db_default=True,
        help_text="A new sign-up waits for an admin; off lets people straight in (UR-MG-6).",
    )
    user_scene_limit_gb = models.PositiveIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(1_000_000)],
        help_text="The total size of scenes a user may have uploaded, in GB; blank for no limit (UR-MG-6).",
    )

    low_disk_areas = models.CharField(
        max_length=100, blank=True, default='', db_default='', editable=False,
        help_text="What lies on the disks that are nearly full, comma-separated; '' when none (#932).",
    )
    known_certificate = models.CharField(
        max_length=64, blank=True, default='', db_default='', editable=False,
        help_text="Fingerprint of the manager's certificate the farm trusts, '' before the first start (#932).",
    )
    alerted_certificate = models.CharField(
        max_length=64, blank=True, default='', db_default='', editable=False,
        help_text="Fingerprint the last certificate alert was about, '' when none (#932).",
    )

    class Meta:
        verbose_name = "Manager settings"
        verbose_name_plural = "Manager settings"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(id=1),
                name="manager_settings_singleton",
            ),
        ]

    def save(self, *args, **kwargs):
        # Force ``pk=1`` so an accidental ``ManagerSettings().save()``
        # never clobbers the singleton with a row at a different id.
        self.pk = 1
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"ManagerSettings(manager_id={self.manager_id})"

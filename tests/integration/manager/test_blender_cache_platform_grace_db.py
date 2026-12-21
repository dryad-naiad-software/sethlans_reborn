# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#326: with real rows, a worker's platform change removes no build; the periodic reconcile does after 24 h."""
from datetime import timedelta

import pytest
from django.utils import timezone

from workers.models import BlenderBuild, SupportedBlenderVersion, Worker
from workers.services.blender_cache import wanted

pytestmark = pytest.mark.django_db


def _platforms():
    return set(BlenderBuild.objects.values_list('platform', flat=True))


def test_a_platform_change_keeps_the_old_builds_until_the_periodic_reconcile_after_24_hours():
    """#326: windows-arm64 to macos-arm64: nothing is removed by the change; the prune removes it 24 h later."""
    SupportedBlenderVersion.objects.all().delete()
    SupportedBlenderVersion.objects.create(series='4.5', resolved_version='4.5.9', is_default=True)
    worker = Worker.objects.create(hostname='flipper', blender_platform='windows-arm64', approval='accepted')
    start = timezone.now()
    wanted.reconcile(now=start)

    Worker.objects.filter(pk=worker.pk).update(blender_platform='macos-arm64')
    assert wanted.reconcile(now=start + timedelta(minutes=5)) == (1, 0)
    assert _platforms() == {'windows-arm64', 'macos-arm64'}

    assert wanted.reconcile(prune_platforms=True, now=start + timedelta(hours=23, minutes=59)) == (0, 0)
    assert wanted.reconcile(prune_platforms=True, now=start + timedelta(hours=24)) == (0, 1)
    assert _platforms() == {'macos-arm64'}

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Integration test: SupportedBlenderVersion.save() when no default exists (#322)."""

import pytest

from workers.models import SupportedBlenderVersion


@pytest.mark.django_db
def test_save_with_no_default_makes_the_highest_series_the_default():
    """#322: saving a non-default row with no default row used to raise on a sliced update."""
    SupportedBlenderVersion.objects.all().delete()
    saved = SupportedBlenderVersion.objects.create(series="4.5", resolved_version="4.5.9")
    assert saved.is_default
    assert SupportedBlenderVersion.objects.get(series="4.5").is_default

    SupportedBlenderVersion.objects.update(is_default=False)
    SupportedBlenderVersion.objects.create(series="5.0", resolved_version="5.0.1")
    SupportedBlenderVersion.objects.create(series="4.2", resolved_version="4.2.19")
    assert list(SupportedBlenderVersion.objects.filter(is_default=True).values_list("series", flat=True)) == ["5.0"]

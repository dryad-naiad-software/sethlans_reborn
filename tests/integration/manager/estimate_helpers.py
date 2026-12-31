# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Not a test module.  Renders with finished, running and waiting pieces for the estimate tests (#857)."""

from datetime import datetime, timedelta, timezone as dt_timezone

import pytest
from django.utils import timezone

from workers.models import Animation, Asset, Job, JobStatus, TiledJob

DONE, RENDERING, QUEUED = JobStatus.DONE, JobStatus.RENDERING, JobStatus.QUEUED
NOW = datetime(2026, 1, 2, 12, 0, tzinfo=dt_timezone.utc)


@pytest.fixture
def fixed_clock(monkeypatch):
    """Django's clock stands still at ``NOW``: rows made in a test, its own times and the answers share one time."""
    monkeypatch.setattr(timezone, 'now', lambda: NOW)


def ago(seconds):
    return NOW - timedelta(seconds=seconds)


def done(seconds, ended_ago=1000, **fields):
    """A finished piece that took ``seconds``."""
    end = timezone.now() - timedelta(seconds=ended_ago)
    return {'status': DONE, 'started_at': end - timedelta(seconds=seconds), 'completed_at': end, **fields}


def rendering(elapsed, **fields):
    """A piece that started ``elapsed`` seconds ago."""
    return {'status': RENDERING, 'started_at': timezone.now() - timedelta(seconds=elapsed), **fields}


def waiting(count=1, **fields):
    return [{'status': QUEUED, **fields} for _ in range(count)]


def add_pieces(asset, pieces, **link):
    """Insert ``pieces`` (field dicts) as jobs without signals; returns them in order.

    ``submitted_at`` is given here and below: the default of the models does not see ``fixed_clock``.
    """
    prefix = '-'.join(f'{name}{render.pk}' for name, render in link.items())
    start = Job.objects.count()
    Job.objects.bulk_create([
        Job(**{'asset': asset, 'name': f'{prefix}-{start + number}', 'output_file_pattern': '//f_####.png',
               'submitted_at': timezone.now(), **link, **piece})
        for number, piece in enumerate(pieces)
    ])
    return list(Job.objects.filter(**link).order_by('pk'))[-len(pieces):]


def animation(asset, *pieces, name='EstimateAnim', **fields):
    row = Animation.objects.create(project=asset.project, asset=asset, name=name, output_file_pattern='//f_####.png',
                                   start_frame=1, end_frame=max(1, len(pieces)), submitted_at=timezone.now(), **fields)
    add_pieces(asset, pieces, animation=row)
    return row


def tiled_job(asset, *pieces, name='EstimateTiles'):
    row = TiledJob.objects.create(project=asset.project, asset=asset, name=name, final_resolution_x=64,
                                  final_resolution_y=64, tile_count_x=2, tile_count_y=2,
                                  submitted_at=timezone.now())
    add_pieces(asset, pieces, tiled_job=row)
    return row


def plain_asset(project, name='EstimateAsset'):
    return Asset.objects.create(project=project, name=name)

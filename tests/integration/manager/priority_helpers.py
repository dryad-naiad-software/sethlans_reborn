# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared helpers for the job priority tests (PR-1 to PR-6).  Not a test module."""

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

JOBS = '/api/jobs/'
ANIMATIONS = '/api/animations/'
TILED_JOBS = '/api/tiled-jobs/'
SUBMISSIONS = '/api/sequence-submissions/'


def priority_url(base, pk):
    return f'{base}{pk}/priority/'


def animation_body(project, asset, **extra):
    body = {
        'name': 'PrioAnim', 'project': str(project.pk), 'asset_id': asset.pk,
        'output_file_pattern': '//render/anim/frame_####.png',
        'start_frame': 1, 'end_frame': 3, 'frame_step': 1,
    }
    body.update(extra)
    return body


def tiled_body(project, asset, **extra):
    body = {
        'name': 'PrioTiled', 'project': str(project.pk), 'asset_id': asset.pk,
        'final_resolution_x': 640, 'final_resolution_y': 480, 'tile_count_x': 2, 'tile_count_y': 2,
    }
    body.update(extra)
    return body


def non_admin_client():
    """A client logged in through a real session as a user who is not staff."""
    user = get_user_model().objects.create_user(username='plain', password='testpass123')
    client = APIClient()
    assert client.login(username=user.username, password='testpass123')
    return client

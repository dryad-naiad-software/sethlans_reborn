# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for the state a project card shows for a render (#859)."""

import pytest

from workers.services.project_card_rules import Pieces, render_state


@pytest.mark.parametrize('status, pieces, held_back, expected', [
    ('RENDERING', Pieces(running=1, ready=3), False, 'rendering'),
    ('RENDERING', Pieces(done=1, ready=3), False, 'rendering'),
    ('QUEUED', Pieces(ready=3), False, 'waiting'),
    ('DISCOVERING', Pieces(), False, 'waiting'),
    ('RENDERING', Pieces(running=1, ready=3), True, 'rendering'),
    ('RENDERING', Pieces(done=1, ready=3), True, 'paused'),
    ('QUEUED', Pieces(ready=3), True, 'paused'),
    ('DISCOVERING', Pieces(), True, 'paused'),
    ('RENDERING', Pieces(done=1, held=3), False, 'paused'),
    ('QUEUED', Pieces(held=2, ready=1), False, 'waiting'),
    ('RENDERING', Pieces(done=4), False, 'assembling'),
    ('RENDERING', Pieces(done=4), True, 'assembling'),
    ('RENDERING', Pieces(done=4, sound_runs=1, sound_waits=1), True, 'assembling'),
    ('RENDERING', Pieces(done=4, sound_waits=1), True, 'paused'),
    ('ASSEMBLING', Pieces(done=4), True, 'assembling'),
], ids=[
    'running', 'between-two-pieces', 'waiting', 'reading-shots', 'last-piece-runs-on', 'project-paused-midway',
    'project-paused', 'reading-shots-paused', 'own-pause', 'one-piece-paused', 'frame-joined', 'joining-goes-on',
    'sound-runs-on', 'sound-held-back', 'joining',
])
def test_an_open_render(status, pieces, held_back, expected):
    """#859: paused only when nothing of the render runs; assembling once every piece has ended."""
    assert render_state(status, pieces, held_back) == expected


@pytest.mark.parametrize('status, pieces, video_open, expected', [
    ('DONE', Pieces(done=4), False, 'done'),
    ('DONE', Pieces(done=4), True, 'assembling'),
    ('ERROR', Pieces(done=2, failed=1, canceled=1), False, 'failed'),
    ('ERROR', Pieces(done=2, canceled=2), False, 'canceled'),
    ('ERROR', Pieces(done=4), False, 'failed'),
    ('PARTLY_DONE', Pieces(done=2, failed=1), False, 'failed'),
    ('CANCELED', Pieces(failed=1, canceled=1), False, 'canceled'),
    ('CANCELED', Pieces(done=2, canceled=2), True, 'canceled'),
    ('ERROR', Pieces(done=2, failed=2), True, 'failed'),
], ids=['done', 'video', 'failed', 'only-canceled', 'joining-failed', 'some-shots-failed', 'canceled-version',
        'canceled-video-waits', 'failed-video-waits'])
def test_an_ended_render(status, pieces, video_open, expected):
    """#859: failed with failed pieces or a failed joining; canceled when nothing failed; a video that waits for
    frames that never come changes neither (#874)."""
    assert render_state(status, pieces, video_open=video_open) == expected

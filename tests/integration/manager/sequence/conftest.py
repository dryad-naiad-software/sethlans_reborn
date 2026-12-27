# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared fixtures of the sequence tests."""

import pytest

from workers.services import shot_system_sweep

from ..unreal_helpers import unreal_asset
from ..unreal_pilot_helpers import ready_worker
from .system_helpers import LINUX, WINDOWS, done, fits, on_system, split_pieces, split_version


@pytest.fixture
def split_farm(admin_client, settings, tmp_path, worker_with_token, make_worker_client, monkeypatch):
    """``(submission, (windows, client), (linux, client))``; the first piece of the long shot is DONE on Linux (#751)."""
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    monkeypatch.setattr(shot_system_sweep, 'watch_started_at', lambda: None)
    win, win_client = worker_with_token
    submission = split_version(admin_client, unreal_asset(), win, win_client)
    lin, lin_client, _token = make_worker_client('sweep-linux')
    on_system(win, WINDOWS)
    on_system(lin, LINUX)
    fits(submission, win, lin)
    done(split_pieces(submission)[0], LINUX)
    return submission, (win, win_client), (lin, lin_client)


@pytest.fixture
def unreal(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    return unreal_asset()


@pytest.fixture
def refusal_other(make_worker_client):
    """A second machine, ready for Unreal; ``(worker, client)``."""
    worker, client, _token = make_worker_client('refusal-other')
    return ready_worker(worker), client

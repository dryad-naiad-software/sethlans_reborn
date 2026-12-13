# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""WM-PA-1: the worker's Pause is saved first, then set; the saved value is restored at start."""
import json

import pytest

from sethlans_worker_agent import config_store, job_processor, worker_pause
from sethlans_worker_agent.web_ui.runtime import handlers_worker
from tests.unit.worker._wsgi_helpers import StartResponseCapture


def _saved():
    return json.loads(config_store.user_config_path().read_text(encoding='utf-8')).get('paused')


def test_pause_saves_before_the_event_is_set(mocker):
    """WM-PA-1: the file already says paused when the event flips."""
    seen = []
    real_set = config_store.set

    def spy(key, value):
        real_set(key, value)
        seen.append(worker_pause.is_paused())
    mocker.patch.object(config_store, 'set', spy)

    job_processor.pause()

    assert seen == [False]  # the event was still clear at the moment the save finished
    assert _saved() is True and job_processor.is_paused()


def test_resume_saves_false_and_clears_the_event():
    job_processor.pause()
    job_processor.resume()
    assert _saved() is False and not job_processor.is_paused()


@pytest.mark.parametrize('first, action', [(False, worker_pause.pause), (True, worker_pause.resume)])
def test_a_failed_save_leaves_the_event_alone(mocker, first, action):
    """WM-PA-1: a save that fails raises and changes nothing in memory."""
    if first:
        worker_pause.pause()
    mocker.patch.object(config_store, 'set', side_effect=OSError('disk full'))

    with pytest.raises(worker_pause.PauseSaveError):
        action()

    assert job_processor.is_paused() is first


@pytest.mark.parametrize('action, text', [('pause', handlers_worker.NOT_PAUSED_TEXT),
                                          ('resume', handlers_worker.NOT_RESUMED_TEXT)])
def test_the_control_answers_503_when_the_save_fails(mocker, action, text):
    """WM-PA-1: the page is told when the save failed."""
    mocker.patch.object(config_store, 'set', side_effect=OSError('read-only'))
    start = StartResponseCapture()

    body = getattr(handlers_worker, f'handle_{action}')(start)

    assert start.status.startswith('503') and json.loads(b''.join(body))['error'] == text


def test_restore_reads_the_saved_pause():
    """WM-PA-1: a worker saved paused starts paused; one saved resumed starts running."""
    config_store.set('paused', True)
    assert worker_pause.restore() is True and job_processor.is_paused()
    config_store.set('paused', False)
    assert worker_pause.restore() is False and not job_processor.is_paused()


def test_restore_without_a_saved_value_starts_running():
    assert worker_pause.restore() is False


def test_an_unreadable_settings_file_starts_paused(caplog):
    """WM-PA-1: an unreadable file never undoes the owner's Pause."""
    path = config_store.user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{not json', encoding='utf-8')

    assert worker_pause.restore() is True
    assert job_processor.is_paused() and 'starting paused' in caplog.text

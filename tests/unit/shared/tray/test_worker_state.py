# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""``shared/tray/worker_state.py``: an answer of the worker page becomes the tray's words (#708)."""

from __future__ import annotations

import pytest

from shared.tray import worker_state as ws


def status(manager_state="accepted", paused=False, jobs=()):
    """The part of ``GET /api/status`` the tray reads."""
    return {"worker": {"manager_state": manager_state, "paused": paused}, "active_jobs": list(jobs)}


@pytest.mark.parametrize(("answer", "text"), [
    (status(), "Ready"),
    (status("unknown"), "Ready"),
    (status(paused=True), "Paused"),
    (status("not_enrolled"), "Not enrolled"),
    (status("already_enrolled"), "Already enrolled on the manager"),
    (status("pending"), "Waiting for approval"),
    (status("disabled"), "Turned off for Sethlans on the manager"),
    # Order: a running job, then the manager's word, then the pause.
    (status("disabled", paused=True), "Turned off for Sethlans on the manager"),
    (status("disabled", jobs=[{"job_id": 1}]), "Rendering"),
    (status(paused=True, jobs=[{"job_id": 1}]), "Rendering (paused, takes no new jobs)"),
])
def test_the_words_for_an_answer(answer, text):
    """#708: the line follows the worker; the first match wins."""
    assert ws.TEXTS[ws.state_from(answer)] == text


@pytest.mark.parametrize("answer", [
    [], None, {}, {"worker": [], "active_jobs": []}, {"worker": status()["worker"]},
    {**status(), "active_jobs": {}}, status(manager_state=None), status(paused="no"),
])
def test_an_answer_of_another_shape_is_refused(answer):
    """#708: another program on the port is not taken for the worker."""
    with pytest.raises(ws.WrongAnswer):
        ws.state_from(answer)

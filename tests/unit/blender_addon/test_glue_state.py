# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The add-on's module memory: the task messages the timer applies, the pairing,
the project list and the field defaults (BA-UI-2..6, BA-UP-1, BA-UP-2, BA-NET-5).
"""
import os
from types import SimpleNamespace

import pytest

from blender_addon.sethlans.core import store
from blender_addon.sethlans.core.facts import ERROR, PROJECT_EXISTING, WARNING, finding
from blender_addon.sethlans.glue import state as state_mod

from ._fakes import PROJECT_ID, stored_connection

OTHER_ID = "0b8f7c1e-6d4a-4c1f-9a7e-2b5d8e9f0a22"
PROJECT = {'id': PROJECT_ID, 'name': "Shot project", 'series': (4, 5)}


def started(kind):
    """A state whose ``kind`` task is running (messages are applied by hand)."""
    st = state_mod.AddonState()
    st.kind, st.active = kind, True
    return st


class _Task:
    def __init__(self, messages):
        self.messages = list(messages)

    def drain(self):
        found, self.messages = self.messages, []
        return found


def test_send_messages_reach_the_panel_state():
    """BA-UP-1, BA-UP-2: a send's messages: stage, upload text, warnings pause, created project, done."""
    st = started('send')
    warning = finding(WARNING, 'PF-W6', "1 more files could not be packed.")
    st.slot = SimpleNamespace(current=_Task([
        ('stage', "Packing a copy…"), ('project', PROJECT), ('findings', [warning]),
        ('progress', 512 * 1024 ** 2, 1024 ** 3),
    ]))
    assert st.drain() is False
    assert (st.stage, st.progress, st.paused) == ("Uploading 50 % (0.5 of 1.0 GB)", (512 * 1024 ** 2, 1024 ** 3), True)
    assert (st.form['project_mode'], st.form['project_id'], st.projects) == (PROJECT_EXISTING, PROJECT_ID, [PROJECT])
    result = {'job_name': "Shot one", 'project_name': "Shot project", 'url': "https://192.0.2.10:8080/projects/x"}
    st.slot.current.messages = [('done', result)]
    assert st.drain() is True
    assert (st.result, st.findings, st.paused, st.active, st.progress) == (result, [], False, False, None)
    assert st.drain() is True  # nothing runs: the timer stops


def test_send_findings_with_an_error_do_not_pause():
    """BA-UP-1: findings that hold an error stop the send; the panel does not offer Send anyway."""
    st = started('send')
    st.apply(('findings', [finding(ERROR, 'PF-E13', "The farm's Blender 4.2 cannot open it.")]))
    st.apply(('error', "The farm's Blender 4.2 cannot open it."))
    assert (st.paused, st.message_is_error, len(st.findings)) == (False, True, 1)


@pytest.mark.parametrize("final, expected_pairing, message", [
    (('error', "Wrong code."), None, "Wrong code."),
    (('cancelled', "Cancelled."), None, "Cancelled."),
    (('done', {'text': "Connected to x as artist.", 'addon_version': "1.0.0"}), None, "Connected to x as artist."),
])
def test_pairing_is_forgotten_on_every_outcome(final, expected_pairing, message):
    """BA-NET-5 steps 5 and 6: the code is cleared whatever the redeem's outcome."""
    st = started('redeem')
    st.pairing = state_mod.Pairing("https://192.0.2.10:8080", "ABCDEFGH")
    st.apply(final)
    assert (st.pairing, st.message) == (expected_pairing, message)


def test_fingerprint_reaches_the_pairing():
    """BA-NET-5 step 3: the fetched fingerprint is kept for the confirm step."""
    st = started('fingerprint')
    st.pairing = state_mod.Pairing("https://192.0.2.10:8080", "ABCDEFGH")
    st.apply(('fingerprint', "ab" * 32))
    st.apply(('done', {}))
    assert (st.pairing.fingerprint, st.pairing.code) == ("ab" * 32, "ABCDEFGH")


@pytest.mark.parametrize("kind, final", [('refresh', ('revoked', "Disconnected by the manager.")),
                                         ('disconnect', ('error', "The manager could not be reached.")),
                                         ('disconnect', ('done', {'revoked': True}))])
def test_losing_the_token_forgets_the_manager(kind, final, user_folder):
    """BA-NET-7, BA-NET-8: after a 401 or a Disconnect the projects go and the store is read again."""
    st = started(kind)
    st.set_projects([PROJECT])
    st.manager_addon_version = "1.0.0"
    store.save(user_folder, stored_connection())
    assert st.connection(user_folder) is not None
    store.delete(user_folder)
    st.apply(final)
    assert (st.projects, st.manager_addon_version, st.connection(user_folder)) == ([], None, None)


def test_refused_store_folder_is_explained(tmp_path, client_home):
    """BA-NET-6: a store folder outside the profile is 'not connected', with the reason for the panel."""
    st = state_mod.AddonState()
    outside = tmp_path / "portable" / "sethlans"
    outside.mkdir(parents=True)
    assert st.connection(str(outside)) is None
    assert "outside your user profile" in st.store_problem


def test_project_items_and_choice():
    """BA-UI-4: the drop-down's items come from the fetched list; a project no longer listed is no choice."""
    st = state_mod.AddonState()
    st.set_projects([PROJECT, {'id': OTHER_ID, 'name': "Old", 'series': None}])
    assert st.project_items == [state_mod.NO_PROJECT_ITEM, (PROJECT_ID, "Shot project", "Blender 4.5", 1),
                                (OTHER_ID, "Old", "Blender version not known", 2)]
    st.form['project_id'] = OTHER_ID
    assert st.chosen_project()['name'] == "Old"
    st.set_projects([PROJECT])
    assert st.chosen_project() is None


@pytest.mark.parametrize("call, expected", [
    (lambda: state_mod.default_device('CYCLES', 'GPU'), 'GPU'),
    (lambda: state_mod.default_device('BLENDER_EEVEE_NEXT', 'GPU'), 'ANY'),
    (lambda: state_mod.default_format('OPEN_EXR'), 'OPEN_EXR'),
    (lambda: state_mod.default_format('FFMPEG'), 'PNG'),
    (lambda: state_mod.default_name(os.path.join("shots", "shot_010.blend")), "shot_010"),
    (lambda: state_mod.default_name(''), ''),
])
def test_field_defaults(call, expected):
    """BA-UI-4: device from the scene's Cycles device, format from the scene's when the farm has it, names from the file."""
    assert call() == expected


def test_dismiss_keeps_a_running_task_on_screen():
    """BA-UI-6: Dismiss clears the outcome, but not while a task runs."""
    st = started('send')
    st.message = "Packing…"
    st.clear_outcome()
    assert st.message == "Packing…"
    st.active = False
    st.clear_outcome()
    assert (st.message, st.result, st.findings) == ('', None, [])


def test_start_keeps_the_outcome_of_a_task_the_timer_had_not_drained(tasks):
    """BA-UP-1, BA-UP-2: a task started right after another ended first applies the ended task's last messages."""
    st = state_mod.AddonState()

    def refresh(ctx):
        ctx.post('projects', [PROJECT])
        return {'addon_version': "2.0.0"}

    tasks.append(st.start('refresh', refresh))
    st.slot.current.finished.wait(5)
    st.slot.current.thread.join(5)
    tasks.append(st.start('send', lambda ctx: None))
    assert (st.projects, st.manager_addon_version, st.kind) == ([PROJECT], "2.0.0", 'send')


def test_disconnect_with_online_access_off_forgets_here_only(user_folder):
    """BA-NET-7: with online access off, Disconnect deletes the store locally and says the token stays valid."""
    st = state_mod.AddonState()
    st.set_projects([PROJECT])
    store.save(user_folder, stored_connection())
    st.forget_here(user_folder, st.connection(user_folder))
    assert not (user_folder / store.STORE_NAME).exists()
    assert (st.kind, st.projects, st.connection(user_folder)) == ('disconnect', [], None)
    assert "Revoke 'studio-pc' on the Connect Blender page" in st.message

# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A worker that stops hands its finished job back at once: it does not ask first why an upload broke off."""
import threading

import pytest
import requests

from sethlans_worker_agent import agent_shutdown, api_extras, job_processor, job_report, keep_sending, room_question
from sethlans_worker_agent.unreal_executor.delivery import Delivery, DeliveryDeps, Outcome
from sethlans_worker_agent.unreal_executor.summary import Summary
from tests.unit.worker.executors._fakes import make_result
from tests.unit.worker.test_keep_sending import JOB, answer, clock, manager, picture  # noqa: F401 - fixtures
from tests.unit.worker.unreal._executor_fakes import params
from tests.unit.worker.unreal.test_keep_sending_unreal import _picture

UPLOAD = requests.Request('POST', 'https://m/api/jobs/4/upload_output/', files={'output_file': ('a.png', b'png')}).prepare()


def _blender(window, _stop, path):
    job_report.report_result(JOB, make_result(output_path=str(path)), job_processor, window)


def _unreal(window, stop, path):
    deps = DeliveryDeps(
        release_job=api_extras.release_job, mark_unreachable=None, upload=api_extras.upload_output_handle, report_pilot=None,
        report_shots=None, upload_frame=None, report_piece=None, upload_sound=None)
    delivery = Delivery(params(), deps, Summary(), None, cause=lambda: 'shutdown' if stop.is_set() else '')
    delivery.window, delivery.send = window, window.until_answered
    delivery.deliver(Outcome('success', flow=_picture(path.parent)), True)


@pytest.mark.parametrize('deliver, handed_back', [(_blender, 'yield-requeue'), (_unreal, 'release')],
                         ids=['blender', 'unreal'])
@pytest.mark.parametrize('stopping', [True, False], ids=['stopping', 'running'])
def test_the_question_is_asked_only_while_the_worker_runs(
        clock, manager, picture, monkeypatch, deliver, handed_back, stopping):  # noqa: F811 - fixtures
    """Its eight seconds are more than the end of a Windows session leaves for the hand-back (#690)."""
    stop, asked = threading.Event(), []

    class Session:
        def send(self, *_args, **_kwargs):
            clock.pass_by(sum(room_question.TIMEOUT_SECONDS))
            asked.append(clock.now)
            raise requests.exceptions.ReadTimeout()

    def breaks_off():
        if stopping:
            stop.set()
        return requests.exceptions.ConnectionError('broken off', request=UPLOAD)

    monkeypatch.setattr(agent_shutdown, '_shutdown_event', stop)
    monkeypatch.setattr(room_question, 'get_session', lambda: Session())
    manager.says['upload_output'] = breaks_off
    clock.during_pause.append(lambda: manager.says.pop('upload_output'))
    start = clock.now

    deliver(keep_sending.Window(4, stop.is_set, clock=clock, sleep=clock.sleep), stop, picture)

    assert len(asked) == (0 if stopping else 1)
    assert (handed_back in manager.calls) is stopping
    if stopping:
        assert clock.now - start < 4  # only the upload's own quick tries

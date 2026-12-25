# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The reason a stopped Unreal job is released with when its own card was lost too (#695).

The manager does not count ``shutdown`` as a failed try, so a job that breaks its card must be released with
``worker_hardware_changed`` whenever the job's own card stop is set at the moment the reason is sent, for every
kind of Unreal job. The run still ends as a shutdown: no re-hash and no more uploads.
"""
import threading

import pytest

from sethlans_worker_agent import api_extras
from sethlans_worker_agent.blender_job_stop import WORKER_HARDWARE_CHANGED, JobStop
from sethlans_worker_agent.unreal_executor import executor, job_run
from sethlans_worker_agent.unreal_executor.delivery import Delivery, DeliveryDeps, Outcome
from sethlans_worker_agent.unreal_executor.outcomes import Cancelled
from sethlans_worker_agent.unreal_executor.summary import Summary
from tests.unit.worker.unreal._executor_fakes import params
from tests.unit.worker.unreal._job_run_world import World
from tests.unit.worker.unreal.sequence._pieces import audio_params, piece_params
from tests.unit.worker.unreal.sequence.test_audio_delivery import _flow as sound_flow
from tests.unit.worker.unreal.sequence.test_piece_delivery import PieceWorld

KINDS = {
    'render': lambda: params(),
    'pilot': lambda: params(kind='pilot'),
    'shots': lambda: params(kind='shots', frame=0),
    'piece': lambda: piece_params(start=100, end=102, lead=2),
    'audio': lambda: audio_params(),
}


class Stops:
    """The worker's shutdown and the job's own card stop, joined as the claim would have joined them."""

    def __init__(self, monkeypatch):
        self.shutdown, self.card = threading.Event(), threading.Event()
        monkeypatch.setattr(executor, 'job_stop', lambda event, job_data: JobStop(event, self.card))


@pytest.fixture
def stops(monkeypatch):
    return Stops(monkeypatch)


def _releases(world):
    return [call[1] for call in world.calls if call[0] == 'release']


def _stopped_world(tmp_path, monkeypatch, kind, stops):
    """A job of ``kind`` whose run is ended by the worker's shutdown."""
    world = World(tmp_path, monkeypatch)
    world.params = KINDS[kind]()
    for name in ('ShotsFlow', 'RangeFlow', 'AudioFlow'):
        monkeypatch.setattr(job_run, name, world._flow_factory)

    def stopped(job):
        stops.shutdown.set()
        raise Cancelled('shutdown')
    world.flow_action = stopped
    return world


@pytest.mark.parametrize('kind', KINDS)
@pytest.mark.parametrize('lost, reason', [(True, WORKER_HARDWARE_CHANGED), (False, 'shutdown')],
                         ids=['card lost', 'normal stop'])
def test_the_release_names_a_lost_card_for_every_kind(tmp_path, monkeypatch, stops, kind, lost, reason):
    world = _stopped_world(tmp_path, monkeypatch, kind, stops)
    if lost:
        stops.card.set()
    result = world.run(stops.shutdown)
    assert result.released and _releases(world) == [reason]
    assert 'quarantine' in world.names() and 'finish' not in world.names()  # the shutdown's time limit holds


def test_a_card_loss_noticed_while_unreal_is_being_ended_is_seen(tmp_path, monkeypatch, stops):
    """The run had already ended as a shutdown; the reason is read when it is sent."""
    world = _stopped_world(tmp_path, monkeypatch, 'render', stops)
    registry = world.registry()
    confirm = registry.confirm_all
    registry.confirm_all = lambda: (stops.card.set(), confirm())[1]
    monkeypatch.setattr(world, 'registry', lambda: registry)
    assert world.run(stops.shutdown).released and _releases(world) == [WORKER_HARDWARE_CHANGED]


@pytest.mark.parametrize('lost, reason', [(True, WORKER_HARDWARE_CHANGED), (False, 'shutdown')],
                         ids=['card lost', 'normal stop'])
def test_a_stop_during_a_pieces_uploads(tmp_path, monkeypatch, stops, lost, reason):
    """A lost card alone lets the frames go up; the worker's stop after it ends them at once."""
    world = PieceWorld(tmp_path, monkeypatch)
    upload = world.upload_frame

    def upload_frame(job_id, frame, handle, filename):
        if lost:
            stops.card.set()
        if frame == 101:
            stops.shutdown.set()
        return upload(job_id, frame, handle, filename)
    world.upload_frame = upload_frame
    result = world.run(stops.shutdown)
    assert result.released and _releases(world) == [reason]
    assert [call[1] for call in world.calls if call[0] == 'frame'] == [100, 101] and 'piece' not in world.names()


@pytest.mark.parametrize('lost, reason', [(True, WORKER_HARDWARE_CHANGED), (False, 'shutdown')],
                         ids=['card lost', 'normal stop'])
def test_a_stop_during_the_sound_upload(tmp_path, lost, reason):
    causes, releases = [''], []

    def upload(*_args, cause):
        causes[0] = 'shutdown'
        assert cause() == 'shutdown'  # a lost card does not hide the worker's stop from a running upload
        return api_extras.PilotReport('stopped', None)
    deps = DeliveryDeps(release_job=lambda job_id, sent: releases.append(sent), mark_unreachable=None, upload=None,
                        report_pilot=None, report_shots=None, upload_frame=None, report_piece=None,
                        upload_sound=upload)
    delivery = Delivery(audio_params(), deps, Summary(), None, cause=lambda: causes[0], card_stopped=lambda: lost)
    result = delivery.deliver(Outcome('success', flow=sound_flow(tmp_path)), True)
    assert result.released and releases == [reason]

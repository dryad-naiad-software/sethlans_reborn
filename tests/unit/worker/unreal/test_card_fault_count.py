# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Three graphics card faults in a row (#783): a bad card is taken out of use, a bad project is refused, and one or two
faults change nothing. A good job on the card in between starts the count again.
"""
import dataclasses
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.cards import vulkan_state
from sethlans_worker_agent.unreal_executor import not_offered, refused_projects
from sethlans_worker_agent.unreal_executor.outcomes import CardStopped
from tests._unreal_system import WINDOWS, pin_system

from ._card_fault_world import LOST, XID, Machine, cards_in_use, is_out  # noqa: F401 - the fixture
from ._executor_fakes import job, outcome, params
from ._job_run_world import World as JobWorld
from ._job_run_world import pilot_flow, png_flow
from ._linux_cards import CARD, FIRST

OURS = params()
OTHER = dataclasses.replace(OURS, archive_sha256='c' * 64)
REFUSED = 'its project made the graphics card stop answering three times in a row on this worker (refused until restart).'
pytestmark = pytest.mark.usefixtures('cards_in_use')


class Worker:

    def __init__(self, tmp_path, monkeypatch):
        self.tmp_path, self.monkeypatch, self.starts = tmp_path, monkeypatch, 0

    def _folder(self):
        self.starts += 1
        folder = self.tmp_path / str(self.starts)
        folder.mkdir()
        return folder

    def fault(self, *projects):
        """One start of each on ``CARD`` that ends on a fault of it."""
        for project in projects:
            machine = Machine(self._folder(), self.monkeypatch, XID, lines=LOST)
            failed = machine.failure(project=refused_projects.project_key(project), asset_id=12, project_id=project.project_id)
            assert isinstance(failed, CardStopped)

    def good_job(self, flow=png_flow, kind='render', key=CARD, **last):
        """A job of ``OURS`` that ended well; ``last``: how its last start ended."""
        folder = self._folder()
        world = JobWorld(folder, self.monkeypatch, kind=kind)
        world.params = dataclasses.replace(world.params, project_id='one')
        pin_system(self.monkeypatch, WINDOWS)  # the job has no real project to check; its start carries the card itself

        def run(job):
            world.runner.runs.append(SimpleNamespace(
                phase='render', outcome=outcome(**last), pre=None, post=None, log_path=folder / 'none.log', zen_ok=True,
                card_watch=SimpleNamespace(key=key, proven=True, log=SimpleNamespace(proven=True),
                                           memory=SimpleNamespace(verdict=lambda: 'right'))))
            return flow(job)
        world.flow_action = run
        assert world.run().success
        assert world.runner.project_id == 'one'  # what the job's starts count their card faults under (#783)


@pytest.fixture
def worker(tmp_path, monkeypatch):
    return Worker(tmp_path, monkeypatch)


def test_the_same_project_three_times_is_refused_and_the_card_stays(worker):
    """#783: or one project could take every card of a farm out of use. The card's count then starts again."""
    worker.fault(OURS, OURS)
    assert refused_projects.refusal(OURS) == ''
    worker.fault(OURS)
    assert refused_projects.refusal(OURS) == REFUSED and not_offered.refused_assets() == (12,)
    assert refused_projects.refusal(OTHER) == '' and refused_projects.refusal(dataclasses.replace(OURS, kind='shots')) == ''
    worker.fault(OTHER, OTHER)
    assert not is_out() and refused_projects.refusal(OTHER) == ''


@pytest.mark.parametrize('projects', [(OURS, OURS, OTHER), (OTHER, OURS, OURS)], ids=['last', 'first'])
def test_faults_of_two_projects_take_the_card_out(worker, projects):
    """#783: no Unreal work on it until the worker restarts, with the page's text for such a card."""
    worker.fault(*projects[:2])
    assert not is_out()
    worker.fault(projects[2])
    assert is_out() and not is_out(FIRST)
    assert vulkan_state.why_not(CARD) == vulkan_state.STOPPED.format(fault='Xid 109')
    assert refused_projects.refusal(OURS) == refused_projects.refusal(OTHER) == ''


def test_a_project_that_ended_well_on_the_other_card_takes_this_one_out(worker):
    """#783: the project is sound on this computer, so the card is not."""
    worker.good_job(key=FIRST)
    worker.fault(OURS, OURS, OURS)
    assert is_out() and refused_projects.refusal(OURS) == ''


@pytest.mark.parametrize('job, again', [
    ({}, True),
    ({'flow': pilot_flow, 'kind': 'pilot'}, True),
    ({'flow': pilot_flow, 'kind': 'pilot', 'exit_code': 1}, False),  # "does not fit": its last start failed
    ({'key': FIRST}, False),                                         # on the other card
], ids=['render', 'pilot', 'pilot that failed', 'another card'])
def test_a_good_job_on_the_card_in_between_starts_the_count_again(worker, job, again):
    """#783: only a job that ended well on this card shows that it recovered."""
    worker.fault(OURS, OURS)
    worker.good_job(**job)
    worker.fault(OURS)
    assert (is_out() or bool(refused_projects.refusal(OURS))) is not again


def uploaded(version, project='one'):
    """``version`` (a letter) of the project with id ``project``: each upload is an archive of its own."""
    asset = {**job()['asset'], 'archive_sha256': version * 64,
             'project_details': {'id': project, 'unreal_cvar_overrides': {}}}
    return params(asset=asset)


V1, V2 = uploaded('1'), uploaded('2')


def test_faults_of_a_refused_project_leave_every_card(worker):
    """#783: it was the project, so its faults on the other card must not count towards that card's three."""
    for key in (CARD, FIRST, CARD, FIRST, CARD):
        vulkan_state.count_fault(key, '', 'ours')
    assert vulkan_state.count_fault(FIRST, '', 'other') == ''
    assert not vulkan_state.why_not(FIRST)


def test_a_new_upload_is_not_a_second_project(worker):
    """#783: the new version is refused when the third fault is its own, and the card stays."""
    worker.fault(V1, V1, V2)
    assert not is_out()
    assert refused_projects.refusal(V2) == REFUSED and refused_projects.refusal(V1) == ''


@pytest.mark.parametrize('faulting, out', [(V2, False), (V1, True)], ids=['a changed version', 'the same version'])
def test_only_the_same_version_that_ran_well_elsewhere_takes_the_card_out(worker, faulting, out):
    """#783: an old version that rendered well says nothing about a changed one."""
    vulkan_state.recovered(FIRST, refused_projects.project_key(V1))
    worker.fault(faulting, faulting, faulting)
    assert is_out() is out
    assert bool(refused_projects.refusal(faulting)) is not out


def test_two_project_ids_take_the_card_out(worker):
    """#783: two projects, not two checksums."""
    worker.fault(V1, V1, uploaded('2', project='two'))
    assert is_out()

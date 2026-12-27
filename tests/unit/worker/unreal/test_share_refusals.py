# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A project file on the share without its pinned checksum, where the share is
a local folder (#750: UL-SH-7), and what leaves this computer (UL-SH-1).
"""
import json
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import config_unreal, share_files, share_folder, unreal_bridge, unreal_share
from sethlans_worker_agent.project_archive.errors import ArchivePinMismatchError, OverlayPinMismatchError
from sethlans_worker_agent.unreal_executor import adapter_log, capabilities, refused_projects
from tests._unreal_worker_state import enable_unreal, unreal_runtime_reset  # noqa: F401
from tests.unit.worker.unreal._executor_fakes import OVERLAY_SHA, SHA, job, params
from tests.unit.worker.unreal._job_run_world import World, png_flow
from tests.unit.worker.unreal.test_reserve import make

FOLDER = '/srv/wrong-place'
OTHER_SHA = 'c' * 64
GOT = 'd' * 64


def params_of(asset_id, archive=SHA, **asset):
    data = job()
    data['asset'].update(id=asset_id, archive_sha256=archive, **asset)
    return params(asset=data['asset'])


def asset_job(asset_id, **asset):
    data = job(43)
    data['asset'].update(id=asset_id, **asset)
    return data


@pytest.fixture()
def local_folder(monkeypatch):
    monkeypatch.setattr(share_folder, 'native_unc', lambda: False)
    monkeypatch.setattr(config_unreal, 'SHARE_FOLDER', FOLDER)
    monkeypatch.setattr(config_unreal, 'CACHE_DIR', '/home/render/unreal')
    unreal_share.reset_for_tests()
    unreal_share.configure(r'\\nas.lan\sethlans', 60, 900, 5)
    yield
    unreal_share.reset_for_tests()


def run(tmp_path, monkeypatch, name, error, asset_id=7, archive=SHA, **asset):
    """One job whose workspace fails with ``error``: ``(result, calls)``."""
    (tmp_path / name).mkdir()
    world = World(tmp_path / name, monkeypatch)
    world.params, world.share_error = params_of(asset_id, archive, **asset), error
    return world.run(), world.calls


class TestWrongFiles:

    def test_the_first_fails_its_job_and_its_checksum_is_not_taken_again(self, tmp_path, monkeypatch, local_folder):
        result, calls = run(tmp_path, monkeypatch, 'a', ArchivePinMismatchError(SHA, GOT))
        assert 'Archive SHA-256 mismatch' in result.error_message and not result.released
        assert refused_projects.asset_ids() == (7,)
        # Another job with the same archive, of another asset: declined before the claim.
        reserver, reach = make()
        assert reserver.try_reserve(asset_job(8)) is None and reach.calls == []
        assert refused_projects.asset_ids() == (7, 8)
        assert unreal_share.state().last_error == unreal_share.NOT_CHECKED  # the share itself is not given up

    def test_another_job_that_already_reads_the_same_file_is_handed_back(self, tmp_path, monkeypatch, local_folder):
        """Many jobs on one bad archive cost one failed job."""
        run(tmp_path, monkeypatch, 'a', ArchivePinMismatchError(SHA, GOT))
        monkeypatch.setattr(refused_projects, 'refusal', lambda params: '')  # they started before the first one failed
        for name in 'bc':
            result, calls = run(tmp_path, monkeypatch, name, ArchivePinMismatchError(SHA, GOT))
            assert result.released and ('release', 'local_conflict') in calls

    @pytest.mark.parametrize('wrong, error', [
        ({'archive_path': 'incoming/Old.zip'}, ArchivePinMismatchError(SHA, GOT)),
        ({'overlay_path': 'old-fixes'}, OverlayPinMismatchError(OVERLAY_SHA, GOT))])
    def test_the_same_checksum_at_the_right_path_is_still_taken(self, tmp_path, monkeypatch, local_folder, wrong, error):
        """An asset with a good checksum but a wrong path does not get the good project refused."""
        result, _calls = run(tmp_path, monkeypatch, 'a', error, asset_id=7, **wrong)
        assert not result.released
        reserver, _reach = make()
        assert reserver.try_reserve(asset_job(7, **wrong)) is None
        assert reserver.try_reserve(asset_job(8)) is not None
        assert refused_projects.asset_ids() == (7,)

    def test_after_a_good_copy_two_wrong_archives_only_fail_their_jobs(self, tmp_path, monkeypatch, local_folder):
        """A file that had its checksum proves the folder: the two archives were saved again."""
        monkeypatch.setattr(share_files, 'folder_proven', lambda: True)
        for name, pin in (('a', SHA), ('b', OTHER_SHA)):
            result, _calls = run(tmp_path, monkeypatch, name, ArchivePinMismatchError(pin, GOT), archive=pin)
            assert not result.released and 'SHA-256 mismatch' in result.error_message
        assert unreal_share.state().last_error == unreal_share.NOT_CHECKED

    def test_wrong_overlays_never_give_the_share_up(self, tmp_path, monkeypatch, local_folder):
        """An overlay is a folder that people edit in place."""
        for name, pin in (('a', OVERLAY_SHA), ('b', OTHER_SHA)):
            result, _calls = run(tmp_path, monkeypatch, name, OverlayPinMismatchError(pin, GOT), overlay_sha256=pin)
            assert not result.released and 'SHA-256 mismatch' in result.error_message
        assert refused_projects.count(refused_projects.OVERLAY) == 2
        assert unreal_share.state().last_error == unreal_share.NOT_CHECKED

    def test_a_second_archive_gives_the_share_up_until_restart(self, tmp_path, monkeypatch, local_folder, caplog):
        run(tmp_path, monkeypatch, 'a', ArchivePinMismatchError(SHA, GOT))
        result, calls = run(tmp_path, monkeypatch, 'b', ArchivePinMismatchError(OTHER_SHA, GOT), asset_id=9,
                            archive=OTHER_SHA)
        assert result.released and ('release', 'share_unavailable') in calls
        monitor = unreal_share._current()
        monitor.finish_check(monitor.begin_check(), True, '')  # a later check that finds the folder changes nothing
        assert unreal_share.state().reachable is False
        note = unreal_bridge.share_note()
        assert FOLDER not in note and FOLDER in caplog.text  # the page is readable without the password
        assert 'Correct share_folder or the mount, then restart the worker.' in note

    def test_where_unc_paths_open_as_they_are_every_mismatch_fails_its_job(self, tmp_path, monkeypatch):
        """UL-WIN-1: Windows keeps its rule, also for the second and for the same file."""
        for name, pin in (('a', SHA), ('b', OTHER_SHA), ('c', SHA)):
            result, _calls = run(tmp_path, monkeypatch, name, ArchivePinMismatchError(pin, GOT), archive=pin)
            assert not result.released and 'SHA-256 mismatch' in result.error_message
        assert refused_projects.asset_ids() == ()


class TestRecord:

    def test_a_project_refused_for_its_card_is_in_the_same_record(self):
        choice = SimpleNamespace(index=0, name='A card', key='pci:1', job_id=42)
        adapter_log.report('Other card', choice, refused_projects.project_key(params_of(5)), lambda reason: None,
                           lambda *alert: True, asset_id=5)
        assert refused_projects.asset_ids() == (5,)
        assert 'another graphics card' in refused_projects.refusal(params_of(6))
        assert refused_projects.asset_ids() == (5, 6)
        assert refused_projects.refusal(params_of(4, OTHER_SHA)) == ''

    def test_a_job_gives_its_asset_to_the_launches(self, tmp_path, monkeypatch):
        """An adapter mismatch is found inside a launch, which knows the project and the asset from its runner."""
        world = World(tmp_path, monkeypatch)
        world.params, world.flow_action = params_of(11), png_flow
        world.run()
        assert world.runner.asset_id == 11

    def test_an_asset_without_an_id_is_refused_all_the_same(self):
        refused_projects.refuse(refused_projects.OVERLAY, f'project-fixes:{OVERLAY_SHA}')
        assert 'its overlay on the share' in refused_projects.refusal(params())
        assert refused_projects.asset_ids() == ()


def test_nothing_sent_to_the_manager_names_the_local_folder(tmp_path, monkeypatch, unreal_runtime_reset,  # noqa: F811
                                                            local_folder):
    """UL-SH-1, UL-SEC-3: job results, calls to the manager, and the capability report of the heartbeat."""
    sent = []
    for name, pin in (('a', SHA), ('b', OTHER_SHA)):
        result, calls = run(tmp_path, monkeypatch, name, ArchivePinMismatchError(pin, GOT), archive=pin)
        sent.append(f'{result!r} {calls!r}')
    state = unreal_share.state()
    assert 'the worker log names it' in state.last_error and FOLDER not in state.last_error
    enable_unreal(monkeypatch, share=r'\\nas.lan\sethlans', share_state=state)
    snapshot = capabilities.snapshot()
    assert snapshot['share'] == r'\\nas.lan\sethlans' and snapshot['share_reachable'] is False
    assert FOLDER not in ' '.join(sent) + json.dumps(snapshot)

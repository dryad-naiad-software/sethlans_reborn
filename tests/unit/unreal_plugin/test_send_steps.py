# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``core/send.py``: the steps of a send with the pinned client scripted (test 16, UP-SND-4 to -7, UP-UI-6)."""
import dataclasses
import hashlib
import os

import pytest

from tests import _unreal_zip_cases

from tests.unit.unreal_plugin._child_world import PROJECT_ID, job_dict


@pytest.fixture
def api_error(plugin):
    errors = plugin.core("errors")
    return lambda text, status=400: errors.ApiError(text, status)


def _sounds(world):
    return [body['sound'] for body in world.client.arguments('create_submission')]


def test_a_zip_send_goes_through_the_steps_in_order_and_sends_what_the_manager_allows(send_world):
    """UP-SND-4: me, the share, the project, the zip, the asset (text parts), one submission per job."""
    world = send_world
    result = world.send(jobs=[job_dict(0), job_dict(1)])
    assert world.client.names() == ['me', 'share_root', 'create_project', 'create_asset', 'create_submission',
                                    'create_submission']
    [project_body] = world.client.arguments('create_project')
    assert project_body == {'name': "My Project", 'renderer': "UNREAL", 'engine_build': "5.8.4-58902052"}
    [fields] = world.client.arguments('create_asset')
    [name] = [entry for entry in os.listdir(world.share / "sethlans-uploads")]
    data = (world.share / "sethlans-uploads" / name).read_bytes()
    assert fields['archive_path'] == f"sethlans-uploads/{name}"
    assert fields['archive_sha256'] == hashlib.sha256(data).hexdigest()
    assert fields['uproject_path'] == "Shot/Shot.uproject"
    assert fields['name'] == name[:-len(".zip")] and fields['source_type'] == "shared_project"
    assert result['project'] == {'id': PROJECT_ID, 'name': "My Project", 'created': True}
    assert result['asset'] == {'id': 41, 'reused': False}
    assert [line.split(":")[0] for line in result['lines']] == ["Sent to project My Project", "Cine0", "Cine1"]


def test_the_uproject_path_comes_from_the_walks_own_folder_name(send_world, tmp_path):
    """5d2 (5c domain review): the folder name of the walk, whatever the folder's path looks like."""
    world = send_world
    other = tmp_path / "Other"
    (tmp_path / "Shot").rename(other)
    world.ctx.project_dir = str(other) + os.sep
    world.send()
    [fields] = world.client.arguments('create_asset')
    assert fields['uproject_path'] == "Other/Shot.uproject"


def test_an_existing_project_is_read_and_a_new_name_is_not_needed(send_world):
    """UP-SND-4 step 3: an existing project is read from the list; its sound is read once."""
    world = send_world
    result = world.send(project_mode="existing", project_id=PROJECT_ID, project_name="")
    assert 'create_project' not in world.client.names() and 'projects' in world.client.names()
    assert result['project']['created'] is False and result['sound_before'] is True


def test_a_taken_project_name_is_retried_once_and_the_result_shows_the_final_name(send_world, api_error):
    """UP-SND-4 step 3: a 400 on ``name`` retries once with the name cut to 35 and ``-<4 hex>``."""
    world = send_world
    world.client.fail['create_project'] = [api_error("name: project with this name already exists.")]
    result = world.send(project_name="N" * 40)
    first, second = world.client.arguments('create_project')
    assert first['name'] == "N" * 40 and second['name'].startswith("N" * 35 + "-") and len(second['name']) == 40
    assert result['project']['name'] == second['name']


def test_a_second_name_error_is_not_retried_again(send_world, api_error):
    """UP-SND-4 step 3: one retry only; the second refusal is the send's error and nothing else was tried."""
    world = send_world
    world.client.fail['create_project'] = [api_error("name: taken."), api_error("name: taken again.")]
    with pytest.raises(world.plugin.core("errors").ApiError, match="taken again"):
        world.send()
    assert world.client.names().count('create_project') == 2 and 'create_asset' not in world.client.names()


def _existing_zip(world):
    """A zip on the share holding the open project, as an existing zip."""
    spec = _unreal_zip_cases
    names = ["Shot/Shot.uproject", "Shot/Content/Maps/Main.umap", "Shot/Content/Seq/S0.uasset",
             "Shot/Content/Presets/P.uasset"]
    path = world.share / "old.zip"
    path.write_bytes(spec.real_zip([spec.Spec(each) for each in names]))
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def test_an_asset_with_the_same_path_hash_and_uproject_is_reused(send_world):
    """UP-SND-4 step 5: equal ``archive_path``, ``archive_sha256`` and ``uproject_path`` mean no new asset."""
    world = send_world
    path, digest = _existing_zip(world)
    world.client.asset_rows = [{'id': 9, 'archive_path': "old.zip", 'archive_sha256': digest,
                                'uproject_path': "Shot/Shot.uproject"}]
    result = world.send(project_mode="existing", project_id=PROJECT_ID, archive_mode="existing",
                        existing_zip=str(path))
    assert 'create_asset' not in world.client.names() and result['asset'] == {'id': 9, 'reused': True}
    assert world.client.arguments('create_submission')[0]['asset'] == 9


def test_an_asset_that_differs_is_created_with_the_stem_and_twelve_hex_of_the_hash(send_world, api_error):
    """UP-SND-4 steps 5, 6: another hash makes a new asset named ``<stem>-<12 hex>``; a taken name is retried once."""
    world = send_world
    path, digest = _existing_zip(world)
    world.client.asset_rows = [{'id': 9, 'archive_path': "old.zip", 'archive_sha256': "0" * 64,
                                'uproject_path': "Shot/Shot.uproject"}]
    world.client.fail['create_asset'] = [api_error("name: asset with this name already exists.")]
    world.send(project_mode="existing", project_id=PROJECT_ID, archive_mode="existing", existing_zip=str(path))
    first, second = world.client.arguments('create_asset')
    assert first['name'] == f"old-{digest[:12]}" and second['name'].startswith(f"old-{digest[:12]}-")
    assert first['archive_sha256'] == digest and first['archive_path'] == "old.zip"


def test_one_failing_job_does_not_stop_the_next(send_world, api_error):
    """UP-SND-6: each job's create is tried; a 400 is that job's line; the send still ends with a result."""
    world = send_world
    world.client.fail['create_submission'] = [api_error("preset: not found."), None]
    result = world.send(jobs=[job_dict(0), job_dict(1)])
    assert [entry['ok'] for entry in result['jobs']] == [False, True]
    assert result['lines'][1] == "Cine0: preset: not found." and result['lines'][2].startswith("Cine1: version 1")


def test_every_job_refused_is_a_failed_send_with_the_lines_kept(send_world, api_error):
    """UP-SND-6: no job created: the send fails, and the result keeps the project, the asset and the lines."""
    world = send_world
    world.client.fail['create_submission'] = [api_error("preset: no."), api_error("preset: no.")]
    with pytest.raises(world.plugin.core("errors").AddonError, match="No sequence render was created"):
        world.send(jobs=[job_dict(0), job_dict(1)])
    assert world.ctx.result['project']['created'] and world.ctx.result['asset'] and len(world.ctx.result['lines']) == 3


def test_a_401_stops_the_send_at_that_job(send_world):
    """UP-SND-7: a revoked token stops the send; the jobs after it are not tried."""
    world = send_world
    world.client.fail['create_submission'] = [None, world.plugin.core("errors").TokenRevoked()]
    with pytest.raises(world.plugin.core("errors").TokenRevoked):
        world.send(jobs=[job_dict(0), job_dict(1), job_dict(2)])
    assert world.client.names().count('create_submission') == 2
    assert len(world.ctx.result['jobs']) == 1


def test_a_401_removes_the_token_and_ends_failed_with_the_revoked_text(send_world):
    """BA-NET-8, UP-SND-7: ``outcome`` removes the stored token (address and fingerprint stay) and ends ``failed``."""
    world = send_world
    plugin = world.plugin
    store = plugin.core("store")
    connection = store.Connection("https://192.0.2.10:8080", "ab" * 32, "sbt_" + "t" * 43, 1, "artist", "pc")
    store.save(str(world.store), connection)
    world.client.fail['me'] = [plugin.core("errors").TokenRevoked()]
    state, _result, error = plugin.core("child_main").outcome(world.ctx, plugin.core("send").run_send, world.values())
    assert (state, error) == ('failed', plugin.core("errors").REVOKED_TEXT)
    kept = store.load(str(world.store))
    assert kept.token is None and kept.manager_url == "https://192.0.2.10:8080"


def _graph_job(index, audio):
    return job_dict(index, "graph", audio=audio)


def test_a_mixed_send_goes_sound_off_first_and_the_project_setting_is_unchanged(send_world):
    """UP-SND-4 (D9): graph without audio then preset, project sound on: ``false`` first, ``true`` second, no warning."""
    world = send_world
    result = world.send(jobs=[job_dict(1), _graph_job(0, audio=False)])
    assert _sounds(world) == [False, True]
    assert (result['sound_before'], result['sound_after']) == (True, True)
    assert result['lines'][1].endswith("sent without sound (no audio output in the preset)")
    assert world.plugin.core("payloads").SOUND_OFF_TEXT not in result['lines']


def test_graphs_without_audio_turn_the_project_off_and_the_next_send_reads_it(send_world):
    """UP-SND-4 (D9): every job without audio: ``false`` with the reason, a warning; the next preset job reads off."""
    world = send_world
    first = world.send(jobs=[_graph_job(0, False), _graph_job(1, False)])
    assert _sounds(world) == [False, False] and first['sound_after'] is False
    assert first['lines'][-1] == world.plugin.core("payloads").SOUND_OFF_TEXT
    again = world.send(project_mode="existing", project_id=PROJECT_ID, jobs=[job_dict(2)])
    assert _sounds(world)[-1] is False and again['sound_before'] is False
    assert again['lines'][1].endswith("sent without sound (the project's sound is off)")
    assert len(again['lines']) == 2


def test_a_refused_sound_job_leaves_the_project_off_and_warns(send_world, api_error):
    """UP-SND-4 (D9): in a mixed send the ``true`` job is refused (400): the setting ends off, and the result says so."""
    world = send_world
    world.client.fail['create_submission'] = [None, api_error("preset: bad.")]
    result = world.send(jobs=[_graph_job(0, False), job_dict(1)])
    assert _sounds(world) == [False, True] and result['sound_after'] is False
    assert result['lines'][-1] == world.plugin.core("payloads").SOUND_OFF_TEXT


def test_a_cancel_between_jobs_keeps_what_was_made(send_world):
    """UP-SND-6: cancelled after one job: the project, the asset, that job's line and the lines so far stay."""
    world = send_world
    original = world.client.create_submission

    def create_then_cancel(body):
        answer = original(body)
        world.ctx.cancel()
        return answer

    world.client.create_submission = create_then_cancel
    with pytest.raises(world.plugin.core("errors").Cancelled):
        world.send(jobs=[job_dict(0), job_dict(1)])
    assert world.client.names().count('create_submission') == 1
    assert [entry['ok'] for entry in world.ctx.result['jobs']] == [True] and len(world.ctx.result['lines']) == 2


@pytest.mark.parametrize("root", ["", r"\\single", "C:\\x"])
def test_an_empty_or_bad_share_root_stops_the_send_before_anything_is_made(send_world, root):
    """UP-SND-4 step 2 (UP-PF-E9): the manager's share root must be usable; no project is created."""
    world = send_world
    world.client.root = root
    with pytest.raises(world.plugin.core("errors").AddonError, match="no usable Sethlans share"):
        world.send()
    assert world.client.names() == ['me', 'share_root']


def test_walk_errors_found_at_send_time_block_the_send_and_keep_the_project(send_world, monkeypatch):
    """UP-ZIP-2 (again in send), UP-SND-6: an error of the walk blocks the zip; the made project stays in the result."""
    world = send_world
    plugin = world.plugin
    link = plugin.core("facts").finding("error", "UP-ZIP-E1", "The project folder has links or special files:", ["x: a link"])
    real = plugin.core("project_walk").walk(str(world.project))
    blocked = dataclasses.replace(real, findings=(link,))
    monkeypatch.setattr(plugin.core("project_walk"), "walk", lambda *args, **kwargs: blocked)
    with pytest.raises(plugin.core("errors").Blocked) as caught:
        world.send()
    assert [item.code for item in caught.value.findings] == ["UP-ZIP-E1"] and world.ctx.result['project']['created']
    assert world.ctx.writer.status['findings'][0][:2] == ["error", "UP-ZIP-E1"]
    assert 'create_asset' not in world.client.names() and not os.path.exists(world.share / "sethlans-uploads")


def test_a_write_error_on_the_share_is_a_fixed_text_without_a_path(send_world, monkeypatch):
    """UP-SND-3 (5c security review): an ``OSError`` from the writer never puts the share's path in the status."""
    world = send_world
    secret = str(world.share)

    def refuse(*args, **kwargs):
        raise PermissionError(13, "Access is denied", secret)

    monkeypatch.setattr(world.plugin.core("zip_writer"), "write", refuse)
    with pytest.raises(world.plugin.core("errors").AddonError) as caught:
        world.send()
    assert "no permission to write" in caught.value.text and secret not in caught.value.text


def test_no_job_ticked_and_a_short_new_name_are_refused(send_world):
    """UP-PF-E3, UP-PF-E12 as the child checks them again: nothing is sent."""
    world = send_world
    errors = world.plugin.core("errors")
    with pytest.raises(errors.AddonError, match="Pick one project"):
        world.send(project_name="abc")
    with pytest.raises(errors.AddonError, match="Tick at least one job"):
        world.plugin.core("send").parse({**world.values(), 'jobs': []})
    assert world.client.log == []


def test_every_create_runs_flagged_as_committing(send_world):
    """UP-SND-3 (M2): the status says ``committing`` while the project, the asset and each submission are created."""
    world = send_world
    seen = []
    for name in ("create_project", "create_asset", "create_submission"):
        original = getattr(world.client, name)

        def spy(arg, original=original, name=name):
            seen.append((name, world.ctx.writer.status['committing']))
            return original(arg)

        setattr(world.client, name, spy)
    world.send()
    assert seen == [("create_project", True), ("create_asset", True), ("create_submission", True)]
    assert world.ctx.writer.status['committing'] is False


def test_a_relative_path_across_drives_is_e11(send_world, monkeypatch):
    """UP-PF-E11 (security): ``relpath`` raising ``ValueError`` (another drive) is the "pick a zip inside" error."""
    world = send_world
    path, _digest = _existing_zip(world)

    def other_drive(*args):
        raise ValueError("path is on mount 'D:', start on mount 'C:'")

    monkeypatch.setattr(os.path, "relpath", other_drive)
    with pytest.raises(world.plugin.core("errors").AddonError, match="Pick a zip inside the share folder"):
        world.send(project_mode="existing", project_id=PROJECT_ID, archive_mode="existing", existing_zip=str(path))


@pytest.mark.parametrize("changes", [{'project_mode': "other"}, {'archive_mode': "tar"}, {'archive_mode': ""}],
                         ids=["project mode", "archive mode", "empty archive mode"])
def test_an_unknown_mode_is_a_bad_request(send_world, changes):
    """UP-SND-1: the child refuses a ``project_mode`` or ``archive_mode`` it does not know; nothing is sent."""
    world = send_world
    with pytest.raises(world.plugin.core("errors").AddonError, match="not understood"):
        world.plugin.core("send").parse(world.values(**changes))
    assert world.client.log == []

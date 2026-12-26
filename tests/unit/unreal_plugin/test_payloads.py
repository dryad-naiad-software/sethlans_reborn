# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``core/payloads.py``: the bodies, names, sound order and result lines of a send (test 16, UP-SND-4, UP-UI-6)."""
import pytest

from tests.unit.unreal_plugin._child_world import job_dict


@pytest.fixture
def pay(plugin):
    return plugin.core("payloads")


def _jobs(plugin, *dicts):
    return plugin.core("payloads").jobs_from_values(list(dicts))


def test_the_bodies_are_exactly_the_keys_the_manager_allows(plugin, pay):
    """UP-SND-4 steps 3, 6, 7: the keys of the client token's create allowlist (UP-MGR-3), nothing else."""
    [job] = _jobs(plugin, job_dict(0))
    assert pay.project_body("Name", "5.8.4-1") == {'name': "Name", 'renderer': "UNREAL", 'engine_build': "5.8.4-1"}
    assert [key for key, _value in pay.asset_fields("pid", "n", "up/a.zip", "S/S.uproject", "ab" * 32)] == [
        'project', 'name', 'source_type', 'archive_path', 'uproject_path', 'archive_sha256']
    assert dict(pay.asset_fields("pid", "n", "p", "u", "h"))['source_type'] == "shared_project"
    assert pay.submission_body(7, job, False) == {
        'asset': 7, 'map': "/Game/Maps/Main.Main", 'sequence': "/Game/Seq/S0.S0", 'preset': "/Game/Presets/P.P",
        'sound': False}


def test_a_retry_name_keeps_the_limit_and_asset_names_follow_the_mode(pay):
    """UP-SND-4: a project name is cut to 35 plus ``-<4 hex>``; an asset name to 255; the existing zip adds 12 hex."""
    assert pay.retry_name("x" * 60, 40, "abcd") == "x" * 35 + "-abcd"
    assert pay.retry_name("short", 40, "abcd") == "short-abcd"
    assert len(pay.retry_name("y" * 400, 255)) == 255
    assert pay.asset_name("Shot-2026", "f" * 64, existing=False) == "Shot-2026"
    assert pay.asset_name("Shot", "0123456789abcdef" * 4, existing=True) == "Shot-0123456789ab"
    assert len(pay.asset_name("z" * 400, "a" * 64, existing=True)) == 255


def test_jobs_without_sound_go_first_in_a_stable_order(plugin, pay):
    """UP-SND-4: graph jobs without an audio node first; the others keep their order."""
    jobs = _jobs(plugin, job_dict(0), job_dict(1, "graph", audio=False), job_dict(2, "graph"),
                 job_dict(3, "graph", audio=False))
    assert [job.index for job in pay.job_order(jobs)] == [1, 3, 0, 2]


@pytest.mark.parametrize("mode, audio, project_sound, expected", [
    ("graph", False, True, (False, "no audio output in the preset")),
    ("graph", False, False, (False, "no audio output in the preset")),
    ("graph", True, False, (False, "the project's sound is off")),
    ("preset", True, False, (False, "the project's sound is off")),
    ("preset", True, True, (True, None)),
    ("graph", True, True, (True, None)),
])
def test_a_jobs_sound_and_its_reason(plugin, pay, mode, audio, project_sound, expected):
    """UP-SND-4: the two reasons; a preset job always counts as having sound."""
    [job] = _jobs(plugin, job_dict(0, mode, audio=audio))
    assert pay.job_sound(job, project_sound) == expected


def _ok(name, sound, reason=None, version=1):
    return {'name': name, 'ok': True, 'version': version, 'status': "DISCOVERING", 'sound': sound, 'reason': reason}


def test_the_sound_after_is_the_last_successful_create(pay):
    """UP-SND-4: a refused create writes nothing; no success leaves the value read in step 3."""
    refused = {'name': "c", 'ok': False, 'error': "no"}
    assert pay.final_sound([_ok("a", False), _ok("b", True), refused], True) is True
    assert pay.final_sound([_ok("a", False), refused], True) is False
    assert pay.final_sound([refused], True) is True
    assert pay.final_sound([], False) is False


def test_the_lines_say_what_was_sent_and_warn_only_when_the_setting_changed(pay):
    """UP-UI-6: one line per job in the four forms; the sound warning only when before and after differ."""
    results = [_ok("A", False, "no audio output in the preset"), _ok("B", False, "the project's sound is off", 2),
               _ok("C", True, None, 3), {'name': "D", 'ok': False, 'error': "preset: not found"}]
    same = pay.result_lines(results, "My Project", True, True)
    assert same == ["Sent to project My Project:",
                    "A: version 1, DISCOVERING, sent without sound (no audio output in the preset)",
                    "B: version 2, DISCOVERING, sent without sound (the project's sound is off)",
                    "C: version 3, DISCOVERING", "D: preset: not found"]
    changed = pay.result_lines(results, "My Project", True, False)
    assert changed[:-1] == same and changed[-1] == pay.SOUND_OFF_TEXT
    assert "Turn it on again on the project page" in changed[-1]


def test_progress_text_reads_like_the_spec(pay):
    """UP-UI-5: ``zipping 42 % (1.2 of 2.9 GB)``."""
    gib = 1024 ** 3
    assert pay.progress_text("zipping", int(1.2 * gib), int(2.9 * gib)) == "zipping 41 % (1.2 of 2.9 GB)"
    assert pay.progress_text("hashing", 0, 0) == "hashing 100 % (0 of 0 bytes)"


@pytest.mark.parametrize("raw", [
    "x", [{'index': 0}], [{**job_dict(0), 'extra': 1}], [{**job_dict(0), 'enabled': "yes"}],
    [{**job_dict(0), 'config_mode': "other"}], [{**job_dict(0), 'index': True}],
    [{**job_dict(0), 'graph_problem': None}], [{**job_dict(0), 'graph_problem': "other"}],
])
def test_jobs_must_be_exactly_the_facts_fields(plugin, pay, raw):
    """UP-SND-1: the request's jobs are refused when they are not the fields of ``JobFacts``."""
    with pytest.raises(plugin.core("errors").AddonError):
        pay.jobs_from_values(raw)

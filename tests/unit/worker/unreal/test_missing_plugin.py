# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The missing Movie Render Queue plugin error (issue #482): the counted log rule, its message and ``launch``."""
import json
import threading
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.unreal_executor import missing_plugin, phases, zen_log
from sethlans_worker_agent.unreal_executor.outcomes import IsolationFailure, JobFailure
from sethlans_worker_agent.unreal_executor.runner_state import MonitorState
from tests.unit.worker.unreal._executor_fakes import outcome
from tests.unit.worker.unreal.test_phases_and_recovery import runner

COUNTS = {'commandlet_class_missing': 1}
P = '[2026.12.01-10.00.00:000][  0]'
REAL_LINE = P + 'LogInit: Error: pythonscriptCommandlet looked like a commandlet, but we could not find the class.'
GOOD_ZEN = [P + r'LogZenServiceInstance: Found command line override ZenDataPath=D:\c\zen\data',
            P + "LogZenServiceInstance: Display: Launching executable 'z.exe', working dir 'D:\\c', "
            r"data dir 'D:\c\zen\data', args '--port 8668 --data-dir D:\c\zen\data'"]
WRONG_PATH = P + r'LogZenServiceInstance: Found command line override ZenDataPath=C:\Users\a\Zen\Data'
WRONG_PORT = P + 'LogZenServiceInstance: Warning: Failed launch service using executable z.exe on port 9999'
ABSENT = {'Plugins': [{'Name': 'Other', 'Enabled': True}]}
MRQ = 'MovieRenderPipeline'
NE = '(not enabled in Demo.uproject)'
LI = 'lists Movie Render Queue'


def uproject(folder, data):
    (folder / 'Demo.uproject').write_text(data if isinstance(data, str) else json.dumps(data), encoding='utf-8')
    return folder


def test_the_rule_is_counted_in_production_and_never_kills_the_launch():
    """Issue #482: ``_spec`` counts the rule live; a real state counts the real line, sets no fatal rule."""
    r, _ = runner()
    spec = r._spec(SimpleNamespace(env={}), 'prep', 1, None, None, False, None, None)
    assert spec.count_rules == phases.MISSING_PLUGIN_RULES and len(spec.count_rules) == 1
    assert all(rule.name != 'commandlet_class_missing' for rule in spec.fatal_rules)
    state = MonitorState(spec, 0.0)
    state.waiter = threading.Event()
    assert state.lines([REAL_LINE], 1.0) is None
    assert state.scan.counts == COUNTS and state.fatal_rule == ''


def entry(enabled, name=MRQ):
    return {'Plugins': [{'Name': name, 'Enabled': enabled}]}


@pytest.mark.parametrize('data,expected', [
    (ABSENT, NE),
    (entry(False), NE),
    ({'FileVersion': 3}, NE),  # no Plugins key: it enables nothing
    ({'plugins': [{'Name': MRQ, 'Enabled': True}]}, NE),  # exact-case key
    (entry('0'), NE),
    (entry(0), NE),
    (entry('no'), NE),
    ('{"Plugins": [{"Name": "MovieRenderPipeline", "Enabled": false, "Enabled": true}]}', NE),  # first key wins
    ('{"Plugins": [{"Name": "MovieRenderPipeline", "Enabled": true, "Enabled": false}]}', LI),
    ({'Plugins': [{'Name': MRQ, 'Enabled': False}, {'Name': MRQ, 'Enabled': True}]}, NE),  # first entry wins
    ({'Plugins': [{'Name': MRQ, 'Enabled': True}, {'Name': MRQ, 'Enabled': False}]}, LI),
    (entry('true'), LI),
    (entry(1), LI),
    (entry('yes'), LI),
    ({'Plugins': [{'name': 'movierenderpipeline', 'enabled': True}]}, LI),  # entry keys ignore case
    ({'Plugins': ['junk', {'Name': MRQ, 'Enabled': True}]}, LI),
])
def test_message_follows_the_project_file(tmp_path, data, expected):
    """Issue #482: read as Unreal does (exact Plugins key, first duplicate wins, TryGetBoolField for Enabled)."""
    assert expected in missing_plugin.message(uproject(tmp_path, data))


@pytest.mark.parametrize('case', ['missing', 'invalid', 'two_files', 'none', 'unreadable', 'non_dict'])
def test_message_has_no_file_hint_when_the_file_cannot_be_judged(tmp_path, case):
    """Issue #482: no single readable file means the plain message, no claim about a file."""
    project = tmp_path
    if case == 'invalid':
        uproject(tmp_path, '{not json')
    elif case == 'non_dict':
        uproject(tmp_path, ['a'])
    elif case == 'two_files':
        uproject(tmp_path, ABSENT)
        (tmp_path / 'Other.uproject').write_text(json.dumps(ABSENT), encoding='utf-8')
    elif case == 'none':
        project = None
    elif case == 'unreadable':
        (tmp_path / 'Demo.uproject').mkdir()   # a folder where the file should be: open() raises OSError
    text = missing_plugin.message(project)
    assert text == missing_plugin.MESSAGE.format(plugin=MRQ, where='')
    assert MRQ in text and 'Edit > Plugins' in text


@pytest.mark.parametrize('counts', [{}, {'commandlet_class_missing': 0}, {'other': 3}])
def test_no_failure_without_the_count(counts):
    """Issue #482: a launch without the log line gets no missing-plugin error."""
    assert missing_plugin.failure_for(counts, None) is None


def test_failure_with_the_count_is_a_job_failure_with_the_message():
    """Issue #482: a count of 1 or more gives the project message as a JobFailure."""
    failure = missing_plugin.failure_for(COUNTS, None)
    assert isinstance(failure, JobFailure) and failure.message == missing_plugin.message(None)


def test_translate_swaps_only_the_marker():
    """Issue #482: the prep script's marker becomes the message; any other error text passes through."""
    assert missing_plugin.translate(' ' + missing_plugin.MARKER + '\n', None) == missing_plugin.message(None)
    assert missing_plugin.translate('Shot discovery failed.', None) == 'Shot discovery failed.'


def prep_runner(tmp_path, lines, counts=COUNTS):
    """A ``PhaseRunner`` whose Zen check is the real ``zen_log.verify_log`` over a log written to ``tmp_path``."""
    run_outcome = outcome()
    run_outcome.rule_counts = dict(counts)
    r, _ = runner(run_outcome=run_outcome)
    log = tmp_path / 'launch.log'
    log.write_text('\n'.join(lines), encoding='utf-8')
    r.job_dir = SimpleNamespace(log=lambda phase, n: log, stdout=lambda phase, n: tmp_path / 'out.txt',
                                ledger=tmp_path / 'procs.json', output=tmp_path / 'output')
    r.config.log_max_bytes = 10 ** 6
    r.verify_zen = zen_log.verify_log
    return r


def test_prep_with_the_count_and_a_good_zen_log_raises_the_missing_plugin_failure(tmp_path):
    """Issue #482: only the prep launch can print the line; with Zen fine, the artist gets the project message."""
    r = prep_runner(tmp_path, GOOD_ZEN)
    with pytest.raises(JobFailure) as exc:
        r.launch('prep', 1, SimpleNamespace())
    assert not isinstance(exc.value, IsolationFailure) and exc.value.message == missing_plugin.message(None)


@pytest.mark.parametrize('lines', [[WRONG_PATH], [WRONG_PORT], [P + 'LogInit: Display: starting']])
def test_prep_with_the_count_and_a_bad_or_empty_zen_log_is_an_isolation_failure(tmp_path, lines):
    """Issue #482: Zen is always checked with its defaults; its failure wins over the missing plugin."""
    r = prep_runner(tmp_path, lines)
    with pytest.raises(IsolationFailure):
        r.launch('prep', 1, SimpleNamespace())


def test_without_the_count_launch_is_unchanged_and_the_project_file_is_not_read(tmp_path, mocker):
    """Issue #482: no count, no error and no read of the .uproject."""
    r = prep_runner(tmp_path, GOOD_ZEN, counts={})
    r.project_dir = tmp_path / 'no-such-folder'
    spy = mocker.spy(missing_plugin, '_project_state')
    assert r.launch('prep', 1, SimpleNamespace()).zen_ok
    assert spy.call_count == 0

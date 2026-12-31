# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A failed Blender render sends the end of its error output too, and its reason names the real error (#889)."""
import json
import logging

import pytest

from shared.render_output import ERROR_OUTPUT_HEADING, OMITTED_HEAD_MARKER, was_cut
from sethlans_worker_agent import agent_logging, config, job_processor, job_report
from sethlans_worker_agent.blender_failure import describe_blender_failure
from sethlans_worker_agent.report_limits import LAST_OUTPUT_MAX_BYTES, json_size
from tests.unit.worker.executors._fakes import make_result
from workers.parent_status_rules import ChildSummary, failure_reason
from workers.piece_names import failure_line
from workers.services.job_retry import _failed_on

ERRORS = "Traceback (most recent call last):\nMemoryError\n"
START = 'Blender exited with code 1. Details: '


def _sent(mocker, **result):
    patch = mocker.patch('sethlans_worker_agent.api_handler.update_job_status', return_value=True)
    mocker.patch('sethlans_worker_agent.api_handler.upload_render_output', return_value=True)
    job_report.report_result({'id': 4, 'name': 'Frame'}, make_result(**result), job_processor)
    return patch.call_args.args[1]


def test_the_error_output_follows_the_normal_output_under_a_heading(mocker):
    """#889: both in one text; a finished render sends its normal output only."""
    texts = dict(stdout='Read blend\nBlender quit', stderr=ERRORS)
    failed = _sent(mocker, success=False, error_message='boom', **texts)['last_output']
    assert failed == f'Read blend\nBlender quit\n\n{ERROR_OUTPUT_HEADING}{ERRORS}'
    assert _sent(mocker, success=False, error_message='boom', stdout='', stderr=ERRORS)['last_output'] == (
        ERROR_OUTPUT_HEADING + ERRORS)
    assert _sent(mocker, **texts)['last_output'] == texts['stdout']


@pytest.mark.parametrize('stdout, stderr', [
    ('Fra:1 Sample\n' * 90_000, ERRORS), ('Read blend\n', 'WARN deprecated\n' * 90_000 + ERRORS),
    ('Fra:1 é\n' * 90_000, 'WARN 漢\x1b\n' * 90_000 + ERRORS),
], ids=['long-output', 'long-errors', 'both-long'])
def test_neither_part_pushes_out_the_other(mocker, stdout, stderr):
    """#889: 64 KB together; the end of both is there and the room is used."""
    sent = _sent(mocker, success=False, error_message='boom', stdout=stdout, stderr=stderr)['last_output']
    normal, errors = sent.split(f'\n{ERROR_OUTPUT_HEADING}')
    assert was_cut(sent)
    assert LAST_OUTPUT_MAX_BYTES - 200 < json_size(sent) <= LAST_OUTPUT_MAX_BYTES
    assert errors.endswith(ERRORS) and normal.endswith(stdout[-9:])
    for part, whole in ((normal, stdout), (errors, stderr)):
        assert part == whole or json_size(part) > LAST_OUTPUT_MAX_BYTES // 2 - 200
        assert whole.endswith(part.removeprefix(OMITTED_HEAD_MARKER))


def test_bytes_that_are_no_text_do_not_make_the_manager_refuse_the_report(mocker):
    """#889: a file name in another code page, and NUL, are written out: the manager stores neither."""
    sent = _sent(mocker, success=False, error_message='boom', stdout='caf\udce9.png\n', stderr='a\x00b\n')['last_output']
    assert sent.startswith('caf\\xe9.png\n') and sent.endswith('a\\x00b\n')
    json.dumps(sent, ensure_ascii=False).encode('utf-8')


NOISE = 'TBBmalloc: skip allocation functions replacement\n'


@pytest.mark.parametrize('stdout, stderr, error', [
    ('', 'Warning: old add-on\n' * 100 + 'Traceback (most recent call last):\n  File "error.py", line 3\n'
     'RuntimeError: out of memory\n', 'RuntimeError: out of memory'),
    ('Error: Cannot read file "a.blend"\nBlender quit\n', NOISE, 'Error: Cannot read file "a.blend"'),
    ('Error: boom\nError: Not freed memory blocks: 3, total unfreed memory 0.001 MB\n', '', 'Error: boom'),
    ('MyException: bad\nCompiled without error\nFra:1 Mem:8M | Error estimate\n', '', 'MyException: bad'),
], ids=['traceback', 'noise-in-the-error-output', 'memory-at-the-end', 'own-exception'])
def test_the_reason_begins_with_the_last_error_line(stdout, stderr, error):
    """#889: the pages show the beginning of a reason, so the error line stands there, then the end of the errors."""
    message = describe_blender_failure(1, stderr, stdout)
    end = f' (end of the error output: {"..." if len(stderr) > 300 else ""}' if stderr else ''
    assert message.startswith(f'Blender exited with code 1. Last error in its output: {error}{end}')
    assert len(message) < 600


def test_a_traceback_whose_exception_is_not_called_error_gives_the_reason():
    """#889: an add-on names its exception as it likes; without an error output the traceback tells it."""
    stdout = 'Traceback (most recent call last):\n  File "a.py", line 3, in f\n    check(x)\nMyBad: nope\n'
    assert describe_blender_failure(1, '', stdout) == (
        'Blender exited with code 1. Last error in its output: Failing line: check(x); MyBad: nope')


def test_a_crash_after_an_early_error_does_not_call_it_the_cause():
    """#889: the worker cannot know the cause; it says only that this was the last error in the output."""
    early = 'Error: Add-on "foo" could not be loaded\n' + 'Fra:1 Sample\n' * 50
    assert describe_blender_failure(-11, '', early) == (
        'Blender exited with code -11. Last error in its output: Error: Add-on "foo" could not be loaded')


@pytest.mark.parametrize('stdout', ['Compiled without error\nno error\n', 'Fra:1 Mem:8M | Error: 0.1\n', ''],
                         ids=['without-error', 'only-progress', 'empty'])
def test_no_error_line_is_made_up(stdout):
    """#889: these name no error, so the reason has the error output, or says that there is none."""
    assert describe_blender_failure(1, NOISE, stdout) == START + NOISE.strip()
    assert describe_blender_failure(1, ' \n', stdout) == START + 'No STDERR.'


def test_the_settings_script_reason_finds_the_traceback_in_the_normal_output():
    """#889: with noise in the error output the reason ended in the noise."""
    stdout = ('Traceback (most recent call last):\n  File "s.py", line 3, in <module>\n    scene.x = 1\nValueError: x\n'
              "Error: script failed, file: 's.py', exiting.\n")
    for stderr in (NOISE, "Error: script failed, file: 's.py', exiting.\n"):
        assert describe_blender_failure(86, stderr, stdout).endswith('Failing line: scene.x = 1; ValueError: x')


@pytest.mark.parametrize('reason', [
    'The scene was refused before it rendered. library /home/ann/a.blend token=abc',
    'Unexpected error during Blender execution: /home/ann/a.blend token=abc',
], ids=['scene-check', 'os-error'])
def test_every_reason_is_masked_when_it_is_sent(mocker, reason):
    """#889: the owner of the project reads the reason, not only an admin; Unreal reasons go the same way."""
    sent = _sent(mocker, success=False, error_message=reason)['error_message']
    assert sent == reason.replace('ann', '[redacted]').replace('abc', '[redacted]')


def test_the_log_file_is_utf_8_on_every_system(monkeypatch, tmp_path):
    """#889: with the code page of Windows a name like this ended in a traceback instead of a line."""
    monkeypatch.setattr(config, 'WORKER_LOG_DIR', tmp_path)
    root = logging.getLogger()
    before, level = root.handlers[:], root.level
    monkeypatch.setattr(root, 'handlers', [])
    try:
        agent_logging.configure_logging('INFO')
        root.handlers[:] = [h for h in root.handlers if isinstance(h, logging.FileHandler)]
        logging.getLogger('sethlans-test').info('漢字.blend \udce9')
        root.handlers[0].close()
    finally:
        monkeypatch.undo()
        root.setLevel(level)
    assert root.handlers == before
    assert '漢字.blend \\udce9' in (tmp_path / 'worker.log').read_text(encoding='utf-8')


def test_the_error_line_survives_what_the_manager_puts_before_and_cuts():
    """#889: three long machine names, then the reason of the render that the frame belongs to, which keeps 500 characters."""
    error = 'RuntimeError: ' + 'x' * 180 + ' the end'
    reason = describe_blender_failure(-1073741819, 'Warning: old add-on\n' * 100 + error + '\n')
    stored = _failed_on(['m' * 63, 'n' * 63, 'o' * 63], reason)
    assert error[:200] in failure_reason(ChildSummary(total=2, done=1, error=1), 'frames',
                                         ('Frame 154', stored))
    assert error[:200] in failure_line('Frame 154', stored)

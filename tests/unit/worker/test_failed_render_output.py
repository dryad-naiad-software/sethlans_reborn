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


def test_the_reason_is_the_end_of_the_error_output():
    """#889: the error itself comes last, after pages of warnings; it was cut off before."""
    message = describe_blender_failure(1, 'Warning: old add-on\n' * 100 + 'RuntimeError: out of memory\n')
    assert message.endswith('RuntimeError: out of memory')
    assert len(message) <= len(START) + 500


@pytest.mark.parametrize('stdout, detail', [
    ('Error: Cannot read file "a.blend"\nBlender quit\n', 'Error: Cannot read file "a.blend"'),
    ('Fra:1 Mem:8M | Error estimate: Error 0.1\nSaved\n', 'No STDERR.'),
    ('Read blend\nBlender quit\n', 'No STDERR.'),
], ids=['error-line', 'only-progress', 'no-error'])
def test_without_an_error_output_the_reason_is_the_error_of_the_normal_output(stdout, detail):
    """#889: Blender 5 writes its own errors there; "No STDERR." said nothing."""
    assert describe_blender_failure(1, ' \n', stdout) == START + detail
    assert describe_blender_failure(1, 'boom', stdout) == START + 'boom'


def test_the_reason_names_no_account():
    """#889: the owner of the project reads the reason, not only an admin."""
    assert describe_blender_failure(1, 'Error: /home/ann/a.blend missing') == START + 'Error: /home/[redacted]/a.blend missing'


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

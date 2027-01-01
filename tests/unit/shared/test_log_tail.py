# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The newest lines of a log file and the limits of a list of lines (#895)."""

import json
import logging
import logging.handlers
from datetime import datetime, timezone

import pytest

from shared import log_lines, log_tail
from shared.log_lines import MAX_JSON_BYTES, MAX_LINES, MAX_TEXT, check_lines, clean_text, json_size
from shared.log_tail import read_log


def _entry(text, level='INFO', at='2026-06-01 12:00:00'):
    return f'[{at}] [{level}] [app.part] {text}\n'


def _write(path, text):
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    return path


def _texts(result):
    return [line['text'] for line in result[0]]


def test_a_line_has_utc_time_level_and_text_and_a_traceback_stays_together(tmp_path):
    """#895: oldest first; the lines of a traceback belong to the line above them, also with Windows line ends."""
    log = _write(tmp_path / 'a.log', _entry('started') + _entry(
        'broke\nTraceback (most recent call last):\n  File "x.py"\nValueError: no', 'ERROR').replace('\n', '\r\n'))

    lines, cut = read_log(log)

    utc = datetime(2026, 6, 1, 12).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    assert lines == [
        {'at': utc, 'level': 'INFO', 'text': '[app.part] started'},
        {'at': utc, 'level': 'ERROR',
         'text': '[app.part] broke\nTraceback (most recent call last):\n  File "x.py"\nValueError: no'}]
    assert not cut
    check_lines(lines)


def test_what_is_no_time_or_level_is_null(tmp_path):
    """#895: a text that only looks like the start of a line never breaks the list."""
    log = _write(tmp_path / 'a.log', 'loose text\n' + _entry('x', 'Level 5', '0001-01-01 00:00:00')
                 + _entry('y', at='2026-13-40 00:00:00'))

    lines, _cut = read_log(log)

    assert [line['level'] for line in lines] == [None, None, 'INFO'] and lines[0]['at'] is lines[2]['at'] is None
    check_lines(lines)


def test_unreadable_bytes_are_replaced(tmp_path):
    """#895: a log written in another encoding is still shown."""
    log = _write(tmp_path / 'a.log', '[2026-06-01 12:00:00] [INFO] [a] caf\u00e9'.encode('cp1252'))

    assert _texts(read_log(log)) == ['[a] caf\ufffd']


def test_only_the_end_of_a_long_log_is_read(tmp_path, monkeypatch):
    """#895: the line the read begins in is dropped, so half a secret at its start is never shown."""
    log = _write(tmp_path / 'a.log', _entry('token=0123456789abcdef-half') + _entry('kept') * 3)
    monkeypatch.setattr(log_tail, 'MAX_READ', len(_entry('kept')) * 3 + 6)

    result = read_log(log)

    assert _texts(result) == ['[app.part] kept'] * 3 and result[1]


@pytest.mark.parametrize('before', range(0, 130, 13))
def test_a_line_longer_than_the_read_limit_shows_its_beginning_and_its_end(tmp_path, monkeypatch, before):
    """#895: such a line at the end of the log gave no lines at all; it is found wherever the blocks begin."""
    monkeypatch.setattr(log_tail, 'MAX_READ', 130)
    monkeypatch.setattr(log_tail, '_LONG', 130)
    log = _write(tmp_path / 'a.log', _entry('old' + '.' * before)
                 + _entry('output:\n' + 'x y\n' * 1400 + 'last words', 'ERROR'))

    [line], cut = read_log(log)

    assert cut and line['level'] == 'ERROR' and line['at'] is not None
    assert line['text'].startswith('[app.part] output:\nx y\n') and line['text'].endswith('x y\nlast words')
    assert read_log(log, without='app') == ([], True)


def test_a_secret_at_the_edge_of_what_is_read_stays_whole(tmp_path, monkeypatch):
    """#895: the beginning and the end of a long line meet in the middle of a token, which is still masked."""
    monkeypatch.setattr(log_tail, 'MAX_READ', 30)
    monkeypatch.setattr(log_tail, '_LONG', 30)
    log = _write(tmp_path / 'a.log', _entry('sent ' + '0a' * 20 + ' ok'))

    assert _texts(read_log(log)) == ['[app.part] sent [redacted] ok']


@pytest.mark.parametrize('end, shown', [(' end', False), ('\nlast words', True)], ids=['one-line', 'lines'])
def test_the_end_of_a_long_line_never_begins_inside_a_secret(tmp_path, monkeypatch, end, shown):
    """#895: what names the secret lies between the two parts that are read; only whole lines of the end are shown."""
    monkeypatch.setattr(log_tail, 'MAX_READ', log_tail._LONG)
    filler = 'x' * (log_tail._LONG - len('SECRETTAIL42 password="') - len('" ' + end))
    log = _write(tmp_path / 'a.log', _entry(
        'A' * 9000 + 'password="' + 'p' * 50 + 'SECRETTAIL42 password="' + filler + '" ' + end))

    [line], cut = read_log(log)

    assert cut and line['text'].startswith('[app.part] AAAA') and 'SECRETTAIL42' not in line['text']
    assert line['text'].endswith('last words') is shown


def test_the_beginning_of_a_long_line_is_masked_before_it_is_cut(tmp_path, monkeypatch):
    """#895: half a token is not recognised any more."""
    monkeypatch.setattr(log_tail, 'MAX_READ', log_tail._LONG)
    before = len(_entry('')) - 1
    text = 'A ' * ((log_tail._HEAD_READ - before - 20) // 2) + '0a' * 20
    log = _write(tmp_path / 'a.log', _entry(text + ' ' + 'x' * 2 * log_tail._LONG))

    [line], _cut = read_log(log)

    assert '0a' not in line['text'] and len(line['text']) <= MAX_TEXT


def test_a_rotated_log_is_read_on_and_a_missing_one_is_empty(tmp_path, monkeypatch):
    """#895: just after a rotation the older file fills up the list; the two together stay within the read limit."""
    log = tmp_path / 'a.log'
    assert read_log(log) == ([], False)
    _write(tmp_path / 'a.log.1', _entry('one') + _entry('two'))
    assert read_log(log) == (read_log(tmp_path / 'a.log.1')[0], False)
    _write(log, _entry('six'))
    assert _texts(read_log(log)) == ['[app.part] one', '[app.part] two', '[app.part] six']

    monkeypatch.setattr(log_tail, 'MAX_READ', len(_entry('six')) * 2 + 5)

    result = read_log(log)
    assert _texts(result) == ['[app.part] two', '[app.part] six'] and result[1]


def test_the_log_cannot_be_rotated_while_it_is_read(tmp_path, monkeypatch):
    """#895: an open file cannot be renamed on Windows, and the line that asks for the rotation would be lost."""
    log = tmp_path / 'a.log'
    handler = logging.handlers.RotatingFileHandler(log, encoding='utf-8')
    logger = logging.getLogger('tests.log_tail')
    monkeypatch.setattr(logger, 'handlers', [handler])
    held = []
    real, lock = log_tail._end_of, handler.lock
    monkeypatch.setattr(log_tail, '_end_of', lambda *args: held.append(lock._is_owned()) or real(*args))
    try:
        read_log(log)
        assert held == [True, True] and not lock._is_owned()
    finally:
        handler.close()


def test_the_newest_lines_win_within_every_limit(tmp_path):
    """#895: at most 700 lines and 96 KiB of JSON."""
    log = _write(tmp_path / 'a.log', ''.join(_entry(str(number)) for number in range(MAX_LINES + 1)))
    lines, cut = read_log(log)
    assert cut and len(lines) == MAX_LINES
    assert (lines[0]['text'], lines[-1]['text']) == ('[app.part] 1', f'[app.part] {MAX_LINES}')

    _write(log, ''.join(_entry(f'{number} ' + '\u00e9' * 500) for number in range(100)))
    lines, cut = read_log(log)
    assert cut and lines[-1]['text'].startswith('[app.part] 99')
    assert MAX_JSON_BYTES - json_size(lines[0]) < len(json.dumps(lines)) <= MAX_JSON_BYTES


def test_a_long_text_keeps_its_end_and_is_masked_before_it_is_cut():
    """#895: a traceback ends with the error itself; a secret at the cut must not survive as a half."""
    secret = 'sbt_' + 'a1' * 30
    text = clean_text('x' * (log_lines._HEAD - 10) + ' ' + secret + ' ' + 'y' * 2000 + '\nValueError: no')

    assert len(text) == MAX_TEXT and text.endswith('\nValueError: no') and 'sbt_' not in text
    assert clean_text(text) == text


def test_characters_a_database_or_a_reader_cannot_take_are_written_out():
    """#895: NUL and half a surrogate pair are refused by some databases."""
    assert clean_text('a' + chr(0) + 'b' + chr(0xD800)) == 'a' + chr(92) + 'x00b?'


GOOD = {'at': '2026-06-01T12:00:00Z', 'level': 'INFO', 'text': 'x'}


def test_lines_of_the_right_shape_pass():
    """#895: what a machine sends."""
    check_lines([])
    check_lines([GOOD, {'at': None, 'level': None, 'text': ''}, {**GOOD, 'at': '2026-06-01T12:00:00.125Z'}] * 200)


@pytest.mark.parametrize('lines', [
    None, {}, [GOOD] * (MAX_LINES + 1), ['x'], [{**GOOD, 'more': 1}], [{'at': None, 'text': 'x'}],
    [{**GOOD, 'at': '2026-06-01T12:00:00'}], [{**GOOD, 'at': '2026-13-01T12:00:00Z'}], [{**GOOD, 'at': 5}],
    [{**GOOD, 'level': 'info'}], [{**GOOD, 'level': []}], [{**GOOD, 'text': None}],
    [{**GOOD, 'text': 'x' * (MAX_TEXT + 1)}], [{**GOOD, 'text': '\u00e9' * MAX_TEXT}] * 20,
], ids=['none', 'object', 'too-many', 'string', 'extra-key', 'missing-key', 'no-z', 'no-month', 'number', 'level-name',
        'level-list', 'no-text', 'long-text', 'too-big'])
def test_lines_of_a_wrong_shape_are_refused(lines):
    """#895: the manager stores nothing it did not check."""
    with pytest.raises(ValueError):
        check_lines(lines)

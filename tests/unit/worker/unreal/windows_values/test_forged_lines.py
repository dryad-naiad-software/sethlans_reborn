# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A project file must not hold the log lines the checks trust (#755, UL-PIC-1, UL-PIC-3, UL-SND-1)."""
import json

import pytest

from sethlans_worker_agent.unreal_executor.windows_values import forged_lines, log_lines
from sethlans_worker_agent.unreal_executor.windows_values.forged_lines import PROJECT_MUST_NOT_CONTAIN

from .test_log_checks import NO_PLUGIN, RT_BY_SETTING, RT_DYNAMIC, RT_OFF, SHADERS_ON, SM6


RAY_TRACING = 'LogRendererCore: Ray tracing is'


def _first(strings, rel):
    return next(filter(None, (forged_lines.check(text, rel) for text in strings)), '')


def check_ini(text, rel):
    return _first(forged_lines.ini_strings(text), rel)


def check_json(text, rel):
    return _first(forged_lines.json_strings(text), rel)


def _refusal(text, rel='Config/DefaultEngine.ini'):
    return f"Project file {rel} contains the text '{text}', which could fake a line of Unreal's log; farm renders refuse it."


def test_every_category_of_the_table_is_one_that_is_read():
    """UL-PIC-1: a row with another category would guard nothing."""
    assert {f'{category}: ' for category, _text in PROJECT_MUST_NOT_CONTAIN} <= set(log_lines.LogReader()._readers)


@pytest.mark.parametrize('line', [*SM6, RT_DYNAMIC, RT_BY_SETTING, RT_OFF, SHADERS_ON, *NO_PLUGIN])
def test_every_trusted_line_is_covered(line):
    """UL-PIC-1, UL-PIC-3, UL-SND-1: the lines themselves, also "disabled" with a reason that counts as no fault."""
    assert check_ini(f'[S]\nk="x\\n{line}"\n', 'a.ini') != ''


@pytest.mark.parametrize('category, text', PROJECT_MUST_NOT_CONTAIN)
def test_each_text_is_found_in_any_case_and_with_gaps(category, text):
    """UL-PIC-3: Unreal turns a joined line into a space, and names ignore case."""
    line = f'{category}: {text}'
    for spelled in (line, line.upper(), line.replace(' ', '  \\\r\n\t'), line.replace(': ', ': Display: ', 1)):
        assert check_ini(f'[S]\nk={spelled}\n', 'Config/DefaultEngine.ini') == _refusal(line)


@pytest.mark.parametrize('ini', [
    '[S]\nk="LogRendererCore: Ray \\x74racing is"',        # a value after its escapes
    '[S]\nk="LogRendererCore: \\122ay \\u0074racing is"',  # octal and UTF-16
    '[S]\nk="LogRendererCore\\x000000000000003A Ray tracing is"',   # any number of digits
    '[S]\nk=LogRendererCore: Ray tra{cing} is',            # braces are dropped
    '[LogRendererCore: Ray tra{cing is\n}]\nk=v',          # a section
    '[S]\nLogRendererCore: Ray tra{}cing is=v',            # a key
], ids=['hex', 'octal', 'long', 'braces', 'section', 'key'])
def test_what_unreal_makes_of_an_ini_file_counts(ini):
    """UL-PIC-3: the raw text of these files does not hold the words."""
    assert RAY_TRACING not in ini
    assert check_ini(ini, 'Config/DefaultEngine.ini') == _refusal(RAY_TRACING)


@pytest.mark.parametrize('text', [
    json.dumps({'Description': 'x\nLogRendererCore: Ray tracing is on'}),
    '{"a": [{"b": "LogRendererCore: Ray trac\\u0069ng is on"}], }',
    '{"LogRendererCore: Ray trac\\u0069ng is": 1}',
    '{"a": "LogRendererCore: Ray trac\\u0069ng is", "A": 1, "a": "x"}',
    '{"a": "x", "a": "LogRendererCore: Ray trac\\u0069ng is"}',
    '{broken LogRendererCore: Ray tracing is',
], ids=['plain', 'escaped', 'name', 'first', 'repeated', 'broken'])
def test_project_and_plugin_files_count_too(text):
    """UL-PIC-3: every decoded name and string, also of a repeated field."""
    assert check_json(text, 'P.uproject') == _refusal(RAY_TRACING, 'P.uproject')


@pytest.mark.parametrize('ini', ['; Ray tracing is on', '[S]\nk="Ray tracing is on\\n"', '; Audio Reverb Plugin: Mine',
                                 '[Core.Log]\nLogRendererCore=Verbose'])
def test_ordinary_words_without_the_category_pass(ini):
    """UL-PIC-3: Unreal's log has the category in front, a comment or a description has not."""
    assert check_ini(ini, 'a.ini') == ''
    assert check_json(json.dumps({'Description': 'Ray tracing is on by default'}), 'P.uproject') == ''


def test_a_comment_with_a_whole_log_line_is_refused():
    """UL-PIC-3: a pasted log line, not ordinary words."""
    assert check_ini('; LogRendererCore: Ray tracing is enabled', 'a.ini') == _refusal(RAY_TRACING, 'a.ini')


@pytest.mark.parametrize('ini', ['', '[S]\nr.RayTracing=True\nk="C:\\\\Rays {a}"\nReverbPlugin=Mine\n',
                                 '[S]\nk=' + 'LogAudio : a ' * 20_000 + ' ' * 60_000 + '{' * 60_000 + '\\' * 60_000,
                                 '[S]\nk="\\x' + '0f' * 200_000 + '"'], ids=['empty', 'ordinary', 'gaps', 'digits'])
def test_other_files_pass_quickly(ini):
    """UL-PIC-3: settings with similar names are no fault, and a hostile file costs one pass."""
    assert check_ini(ini, 'a.ini') == ''
    assert check_json(json.dumps({'a': [ini, 1, None, {'b': True}]}), 'P.uproject') == ''
    assert check_json('[' * 100_000, 'P.uproject') == ''

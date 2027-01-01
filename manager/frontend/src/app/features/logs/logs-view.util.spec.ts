// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { convertToParamMap } from '@angular/router';
import { LogLevel, LogLine } from '../../core/services/log.types';
import { ageText, countText, fileText, levelWord, matching, readView, stateText } from './logs-view.util';

const LEVELS: (LogLevel | null)[] = ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL', null];
const LINES: LogLine[] = LEVELS.map(level => ({ at: '2026-06-15T09:00:00Z', level, text: `Line ${level}` }));
const machine = '0b0e7a52-6a0c-4f6e-9d43-0c2f7f3b1a11';

describe('The words and choices of the Logs page (#895)', () => {
  it('#895: takes only what it knows from the address', () => {
    expect(readView(convertToParamMap({ machine, show: 'errors', search: ' disk ' }))).toEqual({ machine, show: 'errors', search: 'disk' });
    expect(readView(convertToParamMap({ machine: '../auth/user', show: 'all' }))).toEqual({ machine: '', show: '', search: '' });
  });

  it('#895: chooses by level and by text', () => {
    const levels = (show: '' | 'warnings' | 'errors', search = ''): unknown[] =>
      matching(LINES, { machine: '', show, search }).map(({ level }) => level);
    expect(levels('')).toEqual(LEVELS);
    expect(levels('warnings')).toEqual(['WARNING', 'ERROR', 'CRITICAL']);
    expect(levels('errors')).toEqual(['ERROR', 'CRITICAL']);
    expect(levels('warnings', 'line e')).toEqual(['ERROR']);
  });

  it('#895: warnings and errors have words', () => {
    expect(LEVELS.map(levelWord)).toEqual(['Debug', 'Info', 'Warning', 'Error', 'Critical', '']);
  });

  it('#895: says how many lines are shown, and that older ones were left out', () => {
    const copy = (cut: boolean, lines = LINES) => ({ at: '', cut, lines });
    expect([countText(copy(true), 6), countText(copy(true), 2), countText(copy(false), 2), countText(copy(false, LINES.slice(5)), 1)])
      .toEqual(['The newest 6 lines', '2 of the newest 6 lines', '2 of 6 lines', '1 line']);
    expect(ageText('2026-06-15T09:00:00Z', Date.parse('2026-06-15T12:00:00Z'))).toBe(' (3 h ago)');
  });

  it('#895: says what a machine does, and nothing while its lines come as they should', () => {
    expect(stateText('offline', true, false)).toBe('This machine is offline. These are the last lines it sent.');
    expect(stateText('offline', false, false)).toContain('no earlier copy');
    expect(stateText('too_old', false, false)).toBe('Update Sethlans on this machine to see its log.');
    expect(stateText('waiting', false, false)).toContain('Waiting for this machine to send its log.');
    expect(stateText('waiting', true, true)).toBe('Waiting for this machine to send newer lines.');
    expect([stateText('waiting', true, false), stateText('here', true, false)]).toEqual(['', '']);
  });

  it('#895: the file holds one entry after the other, with its time in UTC', () => {
    expect(fileText('Log of manager', '2 lines', [LINES[3], { at: null, level: null, text: 'a\nb' }]))
      .toBe('Log of manager\n2 lines\n\n2026-06-15T09:00:00Z ERROR Line ERROR\na\nb\n');
  });
});

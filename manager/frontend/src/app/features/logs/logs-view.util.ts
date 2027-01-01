// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** What the Logs page shows, as it is kept in the address of the page, and the words for it. */

import { ParamMap } from '@angular/router';
import { LogLevel, LogLine, MachineLogState } from '../../core/services/log.types';
import { NamedChoice } from '../../shared/named-choice.util';
import { MAX_SEARCH } from '../../shared/search-field.component';
import { spanText } from '../../shared/time-text.util';

export type Shown = '' | 'warnings' | 'errors';

export interface LogsView {
  /** The machine whose log is shown; '' for the manager. */
  machine: string;
  show: Shown;
  search: string;
}

/** The newest lines of one log as they were at one moment. */
export interface LogCopy { at: string; cut: boolean; lines: readonly LogLine[]; }

export const SHOWN: readonly (NamedChoice & { value: Shown })[] = [
  { value: '', label: 'Everything' },
  { value: 'warnings', label: 'Warnings and errors' },
  { value: 'errors', label: 'Errors' },
];

const UUID = /^[\da-f]{8}(-[\da-f]{4}){3}-[\da-f]{12}$/i;
const ERRORS: readonly (LogLevel | null)[] = ['ERROR', 'CRITICAL'];
const LEVELS: Record<Shown, readonly (LogLevel | null)[] | null> = {
  '': null, warnings: ['WARNING', ...ERRORS], errors: ERRORS,
};
const WORDS: Record<LogLevel, string> = {
  DEBUG: 'Debug', INFO: 'Info', WARNING: 'Warning', ERROR: 'Error', CRITICAL: 'Critical',
};
const CLOCK = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
const DAY = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric' });

export function readView(params: ParamMap): LogsView {
  const machine = params.get('machine') ?? '';
  return {
    machine: UUID.test(machine) ? machine : '',
    show: SHOWN.find(({ value }) => value === params.get('show'))?.value ?? '',
    search: (params.get('search') ?? '').trim().slice(0, MAX_SEARCH),
  };
}

export function sameView(a: LogsView, b: LogsView): boolean {
  return a.machine === b.machine && a.show === b.show && a.search === b.search;
}

/** The lines that match what is chosen and searched. */
export function matching(lines: readonly LogLine[], { show, search }: LogsView): readonly LogLine[] {
  const levels = LEVELS[show];
  const wanted = search.toLowerCase();
  return lines.filter(({ level, text }) =>
    (!levels || levels.includes(level)) && (!wanted || text.toLowerCase().includes(wanted)));
}

export function sameLines(a: readonly LogLine[], b: readonly LogLine[]): boolean {
  return a.length === b.length && a.every((line, i) => line.at === b[i].at && line.level === b[i].level && line.text === b[i].text);
}

export function levelWord(level: LogLevel | null): string { return level ? WORDS[level] ?? level : ''; }

/** "Dec 31, 14:02:03" in the time of this computer; '' when it is missing or no time. */
export function lineTime(value: string | null): string {
  const time = new Date(value ?? '');
  return Number.isNaN(time.getTime()) ? '' : `${DAY.format(time)}, ${CLOCK.format(time)}`;
}

/** "14:02:03" today, else with the day. */
export function copyTime(at: string, now = new Date()): string {
  const time = new Date(at);
  return time.toDateString() === now.toDateString() ? CLOCK.format(time) : lineTime(at);
}

/** "12 of the newest 700 lines". */
export function countText({ cut, lines }: LogCopy, shown: number): string {
  const all = `${cut ? 'newest ' : ''}${lines.length} ${lines.length === 1 ? 'line' : 'lines'}`;
  if (shown < lines.length) return `${shown} of ${cut ? 'the ' : ''}${all}`;
  return cut ? `The ${all}` : all;
}

/** How long ago the copy was made: " (3 h ago)". */
export function ageText(at: string, now = Date.now()): string {
  return ` (${spanText(Math.max(0, now - new Date(at).getTime()) / 1000)} ago)`;
}

/** What to say of a machine's log; '' while newer lines come as they should. */
export function stateText(state: MachineLogState, copy: boolean, late: boolean): string {
  switch (state) {
    case 'offline':
      return copy ? 'This machine is offline. These are the last lines it sent.'
        : 'This machine is offline, and there is no earlier copy of its log.';
    case 'too_old': return 'Update Sethlans on this machine to see its log.';
    case 'waiting':
    case 'none':
      if (!copy) return 'Waiting for this machine to send its log. This can take half a minute.';
      return late ? 'Waiting for this machine to send newer lines.' : '';
    default: return '';
  }
}

/** The lines as a file: what they are on top, then one entry after the other with its time in UTC. */
export function fileText(title: string, about: string, lines: readonly LogLine[]): string {
  return [title, about, '', ...lines.map(({ at, level, text }) => [at, level, text].filter(Boolean).join(' ')), ''].join('\n');
}

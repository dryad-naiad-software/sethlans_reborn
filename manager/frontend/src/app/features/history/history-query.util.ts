// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** What the history shows, as it is kept in the address of the page. */

import { ParamMap } from '@angular/router';
import { HistoryQuery, HistoryResult } from '../../core/services/render-history.service';
import { MAX_SEARCH } from '../../shared/search-field.component';

/** The days back from now; 'all' for everything that is kept. */
export type Period = '1' | '7' | '30' | 'all';

export interface HistoryView {
  search: string;
  project: string;
  machine: string;
  result: HistoryResult | '';
  period: Period;
}

export const DEFAULT_PERIOD: Period = '7';

export const PERIODS: readonly { value: Period; label: string }[] = [
  { value: '1', label: 'Last 24 hours' },
  { value: '7', label: 'Last 7 days' },
  { value: '30', label: 'Last 30 days' },
  { value: 'all', label: 'All that is kept' },
];

export const RESULTS: readonly { value: HistoryResult | ''; label: string }[] = [
  { value: '', label: 'All results' },
  { value: 'done', label: 'Done' },
  { value: 'failed', label: 'Failed' },
  { value: 'handed_back', label: 'Handed back' },
  { value: 'canceled', label: 'Canceled' },
];

export function readView(params: ParamMap): HistoryView {
  const known = <T extends string>(list: readonly { value: T }[], name: string): T | undefined =>
    list.find(({ value }) => value === params.get(name))?.value;
  return {
    search: (params.get('search') ?? '').trim().slice(0, MAX_SEARCH),
    project: params.get('project') ?? '',
    machine: params.get('machine') ?? '',
    result: known(RESULTS, 'result') ?? '',
    period: known(PERIODS, 'period') ?? DEFAULT_PERIOD,
  };
}

export function sameView(a: HistoryView, b: HistoryView): boolean {
  return (Object.keys(a) as (keyof HistoryView)[]).every(key => a[key] === b[key]);
}

/** The server moves a time before the oldest kept try up to that one. */
export const FROM_THE_START = new Date(0).toISOString();

export function toQuery({ period, ...chosen }: HistoryView, now = new Date()): HistoryQuery {
  const since = period === 'all' ? FROM_THE_START : new Date(now.getTime() - Number(period) * 86_400_000).toISOString();
  return { ...chosen, since };
}

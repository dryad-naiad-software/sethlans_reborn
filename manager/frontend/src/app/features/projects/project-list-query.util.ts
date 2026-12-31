// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** What the project list shows, as it is kept in the address of the page. */

import { ParamMap } from '@angular/router';
import { MAX_PROJECTS, ProjectQuery, RenderState } from '../../core/services/project.service';

/** How many more projects each "Show more" brings: whole rows of one, two and three cards. */
export const PAGE_SIZE = 24;

export type StateFilter = '' | 'rendering' | 'waiting' | 'paused' | 'failed' | 'done' | 'canceled';

export interface ListView {
  search: string;
  /** '' shows every state. */
  state: StateFilter;
  shown: number;
}

export const STATE_FILTERS: readonly { value: StateFilter; label: string }[] = [
  { value: '', label: 'All states' },
  { value: 'rendering', label: 'Rendering' },
  { value: 'waiting', label: 'Waiting' },
  { value: 'paused', label: 'Paused' },
  { value: 'failed', label: 'Failed' },
  { value: 'done', label: 'Done' },
  { value: 'canceled', label: 'Canceled' },
];

/** The server takes a longer search as an error. */
export const MAX_SEARCH = 100;

export function readView(params: ParamMap): ListView {
  const state = params.get('state') ?? '';
  const shown = Number(params.get('show'));
  return {
    search: (params.get('search') ?? '').trim().slice(0, MAX_SEARCH),
    state: STATE_FILTERS.find(filter => filter.value === state)?.value ?? '',
    shown: Number.isInteger(shown) && shown > PAGE_SIZE ? Math.min(shown, MAX_PROJECTS - 1) : PAGE_SIZE,
  };
}

export function sameView(a: ListView, b: ListView): boolean {
  return a.shown === b.shown && sameChoice(a, b);
}

/** The same projects in question, whatever number of them is shown. */
export function sameChoice(a: ListView, b: ListView): boolean {
  return a.search === b.search && a.state === b.state;
}

/** One more than is shown is asked for: its presence says that there are more. */
export function toQuery(view: ListView): ProjectQuery {
  const states: RenderState[] = view.state === 'rendering' ? ['rendering', 'assembling'] : view.state ? [view.state] : [];
  return { states, search: view.search, ordering: '-last_activity', limit: view.shown + 1 };
}

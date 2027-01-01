// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** The words of one try in the history. */

import { ProjectDetail } from '../../core/services/project.service';
import { HistoryEntry, HistoryResult } from '../../core/services/render-history.service';
import { NamedChoice } from '../../shared/named-choice.util';
import { CardTone } from '../../shared/project-card/project-card.util';
import { spanText } from '../../shared/time-text.util';
import { formatTime } from '../project-page/part-text.util';

const RESULTS: Record<HistoryResult, [string, CardTone]> = {
  done: ['Done', 'go'], failed: ['Failed', 'bad'], handed_back: ['Handed back', 'hold'], canceled: ['Canceled', 'dim'],
};

export function resultText({ result, tried_again }: HistoryEntry): string {
  return tried_again ? 'Failed, tried again' : RESULTS[result][0];
}

export function resultTone({ result }: HistoryEntry): CardTone { return RESULTS[result][1]; }

/** "Walk, Frame 12"; a single image has only its name. */
export function renderText({ render_name, piece }: HistoryEntry): string {
  return piece ? `${render_name}, ${piece}` : render_name;
}

/** What the machine reported, else the time from start to end: "45 s", "2 min 5 s", "1 h 20 min". */
export function tookText({ render_time_seconds, started_at, ended_at }: HistoryEntry): string {
  const elapsed = (Date.parse(ended_at) - Date.parse(started_at)) / 1000;
  const seconds = Math.max(1, render_time_seconds ?? elapsed);
  return seconds < 3600 ? formatTime(seconds) : spanText(seconds);
}

/** Two people may each have a project of the same name: then the owner is named too. */
export function projectChoices(projects: readonly Pick<ProjectDetail, 'id' | 'name' | 'owner_username'>[]): NamedChoice[] {
  const count = new Map<string, number>();
  for (const { name } of projects) count.set(name, (count.get(name) ?? 0) + 1);
  return projects.map(({ id, name, owner_username: owner }) =>
    ({ value: id, label: count.get(name)! > 1 && owner ? `${name} (${owner})` : name }));
}

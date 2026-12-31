// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Worker, WorkerRunningJob, WorkerStatus } from '../../core/services/worker.service';
import { CardTone } from '../../shared/project-card/project-card.util';
import { shortTime } from '../../shared/time-text.util';
import { cardsOf, hasCardStatus } from '../workers/worker-cards.util';
import { statusLabel } from '../workers/worker-status.util';

/** A machine as Home shows it. */
export interface MachineLine {
  uuid: string;
  name: string;
  /** "2 graphics cards" or "processor only". */
  cards: string;
  state: string;
  tone: CardTone;
  /** What it works on, or why it does not; '' for nothing to add. */
  detail: string;
  rendering: boolean;
}

/** The order of the machines, and the tone of each state. */
const TONES: [WorkerStatus, CardTone][] = [
  ['RENDERING', 'run'], ['IN_USE', 'hold'], ['IDLE', 'dim'], ['PAUSED', 'hold'], ['OUTSIDE_HOURS', 'dim'],
  ['PENDING', 'hold'], ['DISABLED', 'dim'], ['OFFLINE', 'bad'],
];

function rank(status: WorkerStatus): number {
  const place = TONES.findIndex(([known]) => known === status);
  return place < 0 ? TONES.length : place;
}

/** The cards that render; an older or silent worker has only the name of its card. */
function cardsText(worker: Worker): string {
  const report = worker.card_status;
  if (!hasCardStatus(report)) return worker.gpu_name || 'processor only';
  const count = report.method === 'cpu' ? 0 : cardsOf(report).filter(card => card.ticked === true).length;
  if (count === 0) return 'processor only';
  return count === 1 ? '1 graphics card' : `${count} graphics cards`;
}

/** Each project once; work that makes no pictures (a memory test, sound, a list of shots) is said to be that. */
function workText(jobs: readonly WorkerRunningJob[]): string {
  const rendered = new Set(jobs.filter(job => job.is_render).map(job => job.project_name));
  const other = new Set(jobs.map(job => job.project_name).filter(name => !rendered.has(name)));
  return [...rendered, ...[...other].map(name => `other work for ${name}`)].join(', ');
}

function detailText(worker: Worker, now: Date): string {
  switch (worker.status) {
    case 'RENDERING': return workText(worker.running_jobs ?? []);
    case 'IN_USE': return 'someone is using it';
    case 'IDLE': return 'nothing to do';
    case 'OFFLINE': return `last seen ${shortTime(worker.last_heartbeat, now)}`;
    default: return '';
  }
}

/** Busy, but with nothing that makes pictures: neither "Rendering" nor counted as a machine that renders. */
function onlyOtherWork(worker: Worker): boolean {
  const jobs = worker.running_jobs ?? [];
  return worker.status === 'RENDERING' && jobs.length > 0 && jobs.every(job => !job.is_render);
}

function stateText(worker: Worker): string {
  if (worker.status === 'IDLE') return 'Free';
  return onlyOtherWork(worker) ? 'Working' : statusLabel(worker.status);
}

/** The machines, the busy ones first, then by name. */
export function machineLines(workers: readonly Worker[], now = new Date()): MachineLine[] {
  return [...workers]
    .sort((a, b) => rank(a.status) - rank(b.status) || a.name.localeCompare(b.name))
    .map(worker => ({
      uuid: worker.uuid, name: worker.name, cards: cardsText(worker), state: stateText(worker),
      tone: TONES[rank(worker.status)]?.[1] ?? 'dim', detail: detailText(worker, now),
      rendering: worker.status === 'RENDERING' && !onlyOtherWork(worker),
    }));
}

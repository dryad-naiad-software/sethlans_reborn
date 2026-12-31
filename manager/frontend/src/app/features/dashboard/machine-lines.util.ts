// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Job } from '../../core/services/job.service';
import { CurrentRender, ProjectDetail } from '../../core/services/project.service';
import { Worker, WorkerStatus } from '../../core/services/worker.service';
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
  /** What it renders, or why it does not; '' for nothing to add. */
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

function detailText(worker: Worker, projects: readonly string[], now: Date): string {
  switch (worker.status) {
    case 'RENDERING': return projects.join(', ');
    case 'IN_USE': return 'someone is using it';
    case 'IDLE': return 'nothing to do';
    case 'OFFLINE': return `last seen ${shortTime(worker.last_heartbeat, now)}`;
    default: return '';
  }
}

/** The machines and the jobs that run on them. */
export interface Farm {
  workers: readonly Worker[];
  running: readonly Job[];
}

function renderKey(kind: CurrentRender['kind'], id: string | number): string { return `${kind} ${id}`; }

/** Which render a job is a piece of; a job of none is a render of its own. */
function renderOf(job: Job): string {
  if (job.animation) return renderKey('animation', job.animation);
  if (job.tiled_job) return renderKey('tiled', job.tiled_job);
  return job.sequence_submission ? renderKey('sequence', job.sequence_submission) : renderKey('single', job.id);
}

/**
 * The machines, the rendering ones first, then by name. A Blender job does not name its project, so it is
 * looked up among the `active` ones; a second render of the same project is named after its scene.
 */
export function machineLines(farm: Farm, active: readonly ProjectDetail[], now = new Date()): MachineLine[] {
  const known = new Map(active.map(({ current_render: render, name }) => [render ? renderKey(render.kind, render.id) : '', name]));
  const projects = new Map<number, Set<string>>();
  for (const job of farm.running) {
    const name = job.asset.project_details?.name ?? known.get(renderOf(job)) ?? job.asset.name;
    if (job.assigned_worker === null) continue;
    projects.set(job.assigned_worker, (projects.get(job.assigned_worker) ?? new Set()).add(name));
  }
  return [...farm.workers]
    .sort((a, b) => rank(a.status) - rank(b.status) || a.name.localeCompare(b.name))
    .map(worker => ({
      uuid: worker.uuid, name: worker.name, cards: cardsText(worker),
      state: worker.status === 'IDLE' ? 'Free' : statusLabel(worker.status),
      tone: TONES[rank(worker.status)]?.[1] ?? 'dim',
      detail: detailText(worker, [...projects.get(worker.id) ?? []], now),
      rendering: worker.status === 'RENDERING',
    }));
}

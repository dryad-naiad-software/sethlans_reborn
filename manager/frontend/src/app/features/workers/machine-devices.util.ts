// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** The rows of a machine's card: one per graphics card, and one for the processor where it renders. */

import { Worker, WorkerRunningJob, WorkerStatus } from '../../core/services/worker.service';
import { CardEntry } from '../../core/services/worker-cards.model';
import { CardTone } from '../../shared/project-card/project-card.util';
import { cardLabel, cardsOf, hasCardStatus, stateLabel, stateTone } from './worker-cards.util';

export interface DeviceRow {
  /** Tells the row from the others of its machine, also after a refresh. */
  key: string;
  name: string;
  /** Null while the machine has not reported which part of it works on the job. */
  isCard: boolean | null;
  /** What it works on; null for nothing. */
  job: WorkerRunningJob | null;
  /** What it does, or why it does nothing; '' where the state of the machine says it all. */
  text: string;
  tone: CardTone;
}

/** What a part of the machine does while it has nothing to do. */
const IDLE_TEXTS: Record<WorkerStatus, string> = {
  IDLE: 'nothing to do',
  RENDERING: 'nothing to do',
  IN_USE: 'starts when nobody uses it',
  OUTSIDE_HOURS: 'starts in its hours',
  PAUSED: 'starts when somebody resumes it',
  DISABLED: '', OFFLINE: '', PENDING: '',
};

const TONES: Record<ReturnType<typeof stateTone>, CardTone> = { bad: 'bad', amber: 'hold', good: 'dim', plain: 'dim' };

/** "Lighthouse at dusk, frame 155"; the name of a shot stays as it is. */
export function jobText(job: WorkerRunningJob): string {
  if (!job.piece) return job.is_render ? job.project_name : `other work for ${job.project_name}`;
  const generic = !job.is_render || /^(Frame|Tile) \d/.test(job.piece);
  return `${job.project_name}, ${generic ? job.piece[0].toLowerCase() + job.piece.slice(1) : job.piece}`;
}

function busy(key: string, name: string, isCard: boolean | null, job: WorkerRunningJob): DeviceRow {
  return { key, name, isCard, job, text: jobText(job), tone: 'dim' };
}

function idle(key: string, name: string, isCard: boolean, text: string, tone: CardTone = 'dim'): DeviceRow {
  return { key, name, isCard, job: null, text, tone };
}

/** Why a card has nothing to do: what is wrong with it, its missing tick, the method, or the machine's state. */
function idleCard(worker: Worker, card: CardEntry, name: string): DeviceRow {
  const row = (text: string, tone?: CardTone): DeviceRow => idle(card.key, name, true, text, tone);
  if (card.state !== 'ok' && card.state !== 'unticked') return row(stateLabel(card.state), TONES[stateTone(card.state)]);
  if (card.state === 'unticked' || card.ticked !== true) return row('not used by Sethlans');
  const forUnreal = worker.unreal_capabilities?.enabled === true;
  if (worker.card_status?.method === 'cpu' && !forUnreal) return row('not used, the processor renders');
  return row(IDLE_TEXTS[worker.status] ?? '');
}

/**
 * Where a job runs that is on no card of the list: where its claim says, else on the processor, unless a free card may
 * have it since the last report.
 */
function otherPlace(worker: Worker, job: WorkerRunningJob, free: CardEntry[]): [string, boolean | null] {
  // A claimed card that is not in the list is gone from the machine.
  if (job.card_keys) return job.card_keys.length ? ['Graphics card', true] : ['Processor', false];
  const method = worker.card_status?.method;
  if (method === 'gpu') return ['Graphics card', true];
  // Unreal renders on the ticked cards, whatever Blender uses.
  const onlyProcessor = method === 'cpu' && worker.unreal_capabilities?.enabled !== true;
  return onlyProcessor || !free.some(card => !card.job_id) ? ['Processor', false] : ['Not reported yet', null];
}

/** The rows of the jobs that are on no card of the list. */
function otherRows(worker: Worker, jobs: WorkerRunningJob[], free: CardEntry[]): DeviceRow[] {
  if (jobs.length) return jobs.map(job => busy(`job-${job.id}`, ...otherPlace(worker, job, free), job));
  // With this method Blender uses no card, so without this row nothing would say where the machine renders.
  return worker.card_status?.method === 'cpu' ? [idle('processor', 'Processor', false, IDLE_TEXTS[worker.status] ?? '')] : [];
}

/** Whether a job is on a card: by its claim (#916), else by what the card reports, which may be behind. */
function isOn(card: CardEntry, job: WorkerRunningJob): boolean {
  return job.card_keys ? job.card_keys.includes(card.key) : job.id === card.job_id;
}

/** The job a card works on: the one claimed last, because an older one only sends its result (#916). */
export function jobOn(card: CardEntry, jobs: readonly WorkerRunningJob[]): WorkerRunningJob | undefined {
  return jobs.filter(job => isOn(card, job)).at(-1);
}

/** Without the jobs that only send their result from the processor, which takes one job at a time (#916). */
function withoutSentFromProcessor(jobs: WorkerRunningJob[]): WorkerRunningJob[] {
  const newest = jobs.filter(job => job.card_keys?.length === 0).at(-1);
  return jobs.filter(job => job.card_keys?.length !== 0 || job === newest);
}

function cardRows(worker: Worker, cards: CardEntry[], jobs: WorkerRunningJob[]): DeviceRow[] {
  const rows = cards.map(card => {
    const job = jobOn(card, jobs);
    const name = cardLabel(card, cards);
    return job ? busy(card.key, name, true, job) : idleCard(worker, card, name);
  });
  const left = jobs.filter(job => !cards.some(card => isOn(card, job)));
  const free = cards.filter((card, i) => !rows[i].job && card.ticked === true && card.state === 'ok');
  // The card says which job it holds at the next sign of life; until then there may be only one it can be.
  if (left.length === 1 && !left[0].card_keys && free.length === 1 && worker.card_status?.method === 'gpu') {
    return rows.map(row => row.key === free[0].key ? busy(row.key, row.name, true, left[0]) : row);
  }
  return [...rows, ...otherRows(worker, left, free)];
}

export function deviceRows(worker: Worker): DeviceRow[] {
  // An offline machine keeps its jobs until they are given back; nobody knows whether it still works on them.
  const jobs = worker.status === 'OFFLINE' ? [] : withoutSentFromProcessor(worker.running_jobs ?? []);
  const cards = cardsOf(worker.card_status);
  if (cards.length) return cardRows(worker, cards, jobs);
  // A machine that sent no report of its cards may still have named one.
  const named = hasCardStatus(worker.card_status) ? '' : worker.gpu_name;
  const name = named || 'Processor only';
  if (!jobs.length) return [idle('machine', name, !!named, IDLE_TEXTS[worker.status] ?? '')];
  return jobs.map(job => busy(`job-${job.id}`, name, !!named, job));
}

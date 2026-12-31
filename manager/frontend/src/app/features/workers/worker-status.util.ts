// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Worker, WorkerStatus } from '../../core/services/worker.service';
import { CardTone } from '../../shared/project-card/project-card.util';
import { shortTime } from '../../shared/time-text.util';

const LABELS: Record<WorkerStatus, string> = {
  PENDING: 'Waiting for approval',
  DISABLED: 'Off for Sethlans',
  OFFLINE: 'Offline',
  PAUSED: 'Paused',
  OUTSIDE_HOURS: 'Outside its hours',
  IN_USE: 'In use',
  RENDERING: 'Rendering',
  IDLE: 'Ready',
};

const TONES: Record<WorkerStatus, CardTone> = {
  PENDING: 'hold', DISABLED: 'dim', OFFLINE: 'bad', PAUSED: 'hold', OUTSIDE_HOURS: 'dim',
  IN_USE: 'hold', RENDERING: 'run', IDLE: 'go',
};

/** The words for a status code. */
export function statusLabel(status: WorkerStatus): string {
  return LABELS[status] ?? status;
}

/** Busy, but with nothing that makes pictures (a memory test, sound, a list of shots): not "Rendering". */
export function onlyOtherWork(worker: Worker): boolean {
  const jobs = worker.running_jobs ?? [];
  return worker.status === 'RENDERING' && jobs.length > 0 && jobs.every(job => !job.is_render);
}

export interface MachineState {
  text: string;
  tone: CardTone;
}

/** The state of a machine as its card shows it: "Rendering", "Ready", "Offline since 07:55". */
export function machineState(worker: Worker, now = new Date()): MachineState {
  const tone = TONES[worker.status] ?? 'dim';
  if (onlyOtherWork(worker)) return { text: 'Working', tone };
  const since = worker.status === 'OFFLINE' ? shortTime(worker.last_heartbeat, now) : '';
  return { text: statusLabel(worker.status) + (since && ` since ${since}`), tone };
}

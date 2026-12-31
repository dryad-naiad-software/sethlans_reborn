// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** The words of one part of a render: a frame, a tile or a shot. */

import { Job } from '../../core/services/job.service';
import { CardTone } from '../../shared/project-card/project-card.util';

export const PART_STATES: Record<string, string> = {
  QUEUED: 'Waiting', RENDERING: 'Rendering', ASSEMBLING: 'Being put together', DONE: 'Done', ERROR: 'Failed', CANCELED: 'Canceled',
};

const TONES: Record<string, CardTone> = { RENDERING: 'run', ASSEMBLING: 'run', DONE: 'go', ERROR: 'bad' };

export function partTone({ status, is_paused }: Pick<Job, 'status' | 'is_paused'>): CardTone {
  return status === 'QUEUED' && is_paused ? 'hold' : TONES[status] ?? 'dim';
}

/** "Workstation 1, Radeon RX 7900 XT"; a machine that was removed has no name any more. */
export function machineText(machine: string | null, renderedOn: string | null): string {
  return renderedOn ? `${machine || 'removed machine'}, ${renderedOn}` : machine ?? '';
}

/** "45 s", "2 min 5 s"; '' when it is not known. */
export function formatTime(seconds: number | null): string {
  if (!seconds || seconds <= 0) return '';
  const whole = Math.max(1, Math.round(seconds));
  return whole < 60 ? `${whole} s` : `${Math.floor(whole / 60)} min ${whole % 60} s`;
}

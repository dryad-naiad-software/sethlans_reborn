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

/** "Frame 3", "Tile 2, 1", "Frame 3, tile 2, 1" from the name the server gives a part, else that name. */
export function partName(name: string, parent: string): string {
  const rest = name.startsWith(parent) ? name.slice(parent.length) : name;
  const found = /^(?:_Frame_(-?\d+))?(?:_Tile_(\d+)_(\d+))?$/.exec(rest);
  if (!found || !rest) return name;
  const tile = found[2] === undefined ? '' : `tile ${found[2]}, ${found[3]}`;
  const text = [found[1] === undefined ? '' : `frame ${Number(found[1])}`, tile].filter(Boolean).join(', ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** "45 s", "2 min 5 s"; '' when it is not known. */
export function formatTime(seconds: number | null): string {
  if (!seconds || seconds <= 0) return '';
  const whole = Math.max(1, Math.round(seconds));
  return whole < 60 ? `${whole} s` : `${Math.floor(whole / 60)} min ${whole % 60} s`;
}

// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** Small readings of a row of the worker list. */

import { Worker } from '../../core/services/worker.service';

/** Fields a card action's answer replaces on its row at once. */
export type WorkerCardPatch =
  Partial<Pick<Worker, 'card_status' | 'card_alert_dismissals' | 'card_choice_request'>>;

/** The row after an admin action; the answers carry null for what only the list has, so that stays. */
export function withAnswer(row: Worker, answer: Worker): Worker {
  // Turning a machine off gives its renders back to the queue; one that is left is in the next refresh.
  const known = answer.disabled && !row.disabled ? [] : row.running_jobs;
  return {
    ...row, ...answer,
    benchmark_display: answer.benchmark_display ?? row.benchmark_display,
    running_jobs: answer.running_jobs ?? known,
  };
}

/** The system a machine renders Unreal work on; '' when it does not, or did not say which. */
export function unrealText(capabilities: Worker['unreal_capabilities']): string {
  if (capabilities?.enabled !== true) return '';
  const { system } = capabilities;
  if (system === 'windows') return 'renders on Windows';
  return system === 'linux' ? 'renders on Linux' : '';
}

/** "Linux 6.8.0-52-generic" is "Linux" at a glance, and "Darwin" is what a Mac calls its own. */
export function systemName(os: string): string {
  const name = (os ?? '').trim().split(' ')[0];
  return name === 'Darwin' ? 'macOS' : name;
}

/** The URL when it parses with an http: or https: scheme, else `null`. */
export function httpUrl(url: string | null): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? url : null;
  } catch {
    return null;
  }
}

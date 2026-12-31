// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** The headline and the order of the Machines page. */

import { Worker } from '../../core/services/worker.service';
import { keepOrder } from '../../shared/keep-order.util';
import { deviceRows } from './machine-devices.util';
import { alertCount } from './worker-cards.util';

function areText(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** '' while the only renders are too new for their machines to have said what they run on. */
function renderingText(accepted: readonly Worker[]): string {
  const all = accepted.flatMap(deviceRows).filter(row => row.job?.is_render);
  const rows = all.filter(row => row.isCard !== null);
  if (all.length && !rows.length) return '';
  const cards = rows.filter(row => row.isCard).length;
  const processors = rows.length - cards;
  const parts = [
    ...(cards ? [areText(cards, 'graphics card', 'graphics cards')] : []),
    ...(processors ? [areText(processors, 'processor', 'processors')] : []),
  ];
  return parts.length ? `${parts.join(' and ')} ${rows.length === 1 ? 'is' : 'are'} rendering` : 'nothing is rendering';
}

/** "4 of 5 are online, 3 graphics cards are rendering."; the machines that wait to join do not count. */
export function machinesSentence(workers: readonly Worker[]): string {
  const accepted = workers.filter(worker => worker.approval !== 'pending');
  if (!accepted.length) return 'No machines yet.';
  const off = accepted.filter(worker => worker.status === 'DISABLED').length;
  const online = accepted.filter(worker => worker.status !== 'OFFLINE').length - off;
  return [
    `${online} of ${accepted.length} ${online === 1 ? 'is' : 'are'} online`,
    ...(off ? [`${off} ${off === 1 ? 'is' : 'are'} off for Sethlans`] : []),
    renderingText(accepted),
  ].filter(Boolean).join(', ') + '.';
}

/**
 * Machines with a card alert first, else in the server's order, which is by name. With `keep` the shown ones stay
 * where they are: somebody works on the page, and a card that moves would lose the focus.
 */
export function orderMachines(shown: readonly Worker[], fresh: readonly Worker[], keep: boolean): Worker[] {
  const alerted = (worker: Worker): number => alertCount(worker.card_status) > 0 ? 0 : 1;
  const sorted = [...fresh].sort((a, b) => alerted(a) - alerted(b));
  if (!keep) return sorted;
  const named = (workers: readonly Worker[]) => workers.map(worker => ({ id: worker.uuid, worker }));
  return keepOrder(named(shown), named(sorted)).map(row => row.worker);
}

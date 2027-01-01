// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Worker } from '../../core/services/worker.service';
import { CardTone } from '../../shared/project-card/project-card.util';
import { hasPending } from './worker-card-choice.util';
import { alertLabel, alertsOf, cardLabel, cardsOf, hasCardStatus } from './worker-cards.util';

/** One line on a closed card; its details say more. */
export interface MachineNote {
  kind: 'alert' | 'problem' | 'speed' | 'choice' | 'version';
  text: string;
  tone: CardTone;
}

function andMore(first: string, count: number): string {
  return count > 1 ? `${first}, and ${count - 1} more` : first;
}

/** What needs a look on a machine: card alerts, a problem, a failed speed test, a waiting change, another version. */
export function machineNotes(worker: Worker): MachineNote[] {
  const notes: MachineNote[] = [];
  const alerts = alertsOf(worker.card_status);
  if (alerts.length) {
    const first = `${alertLabel(alerts[0].kind)}: ${cardLabel(alerts[0], cardsOf(worker.card_status))}`;
    notes.push({ kind: 'alert', text: andMore(first, alerts.length), tone: 'bad' });
  }
  if (hasCardStatus(worker.card_status) && worker.card_status.problem) {
    notes.push({ kind: 'problem', text: worker.card_status.problem, tone: 'bad' });
  }
  const failed = (worker.benchmark_display ?? []).filter(item => item.settings_reported && item.status === 'failed');
  if (failed.length) {
    const first = `Speed test failed: ${failed[0].device_name || failed[0].device_key}`;
    notes.push({ kind: 'speed', text: andMore(first, failed.length), tone: 'bad' });
  }
  if (hasPending(worker.card_choice_request)) {
    notes.push({ kind: 'choice', text: 'A change of its graphics cards is waiting for the machine', tone: 'run' });
  }
  if (worker.version_status === 'different') {
    notes.push({ kind: 'version', text: `Version ${worker.software_version} is not the manager's version`, tone: 'hold' });
  }
  return notes;
}

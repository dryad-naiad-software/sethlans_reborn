// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { WorkerStatus } from '../../core/services/worker.service';

const LABELS: Record<WorkerStatus, string> = {
  PENDING: 'Waiting for approval',
  DISABLED: 'Disabled',
  OFFLINE: 'Offline',
  PAUSED: 'Paused',
  OUTSIDE_HOURS: 'Outside its hours',
  IN_USE: 'In use',
  RENDERING: 'Rendering',
  IDLE: 'Idle',
};

/** The words the Machines page shows for a status code. */
export function statusLabel(status: WorkerStatus): string {
  return LABELS[status] ?? status;
}

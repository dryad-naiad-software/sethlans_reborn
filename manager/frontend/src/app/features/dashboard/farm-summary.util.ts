// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { FarmSummary } from '../../core/services/farm-summary.service';

/** The server stops counting at 1,000 and answers 1001 for "more". */
export const JOBS_AHEAD_STOP = 1000;

/** The line about the caller's place in the queue (UR-FS-2); null when there is no queued work. */
export function jobsAheadText(summary: FarmSummary): string | null {
  const ahead = summary.jobs_ahead;
  if (ahead === null || ahead === undefined) return null;
  if (ahead > JOBS_AHEAD_STOP) return 'More than 1,000 jobs ahead of yours';
  if (ahead === 0) return 'Yours is next.';
  return `About ${ahead.toLocaleString('en-US')} ${ahead === 1 ? 'job' : 'jobs'} ahead of yours`;
}

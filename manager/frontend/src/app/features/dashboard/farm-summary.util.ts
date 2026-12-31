// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { FarmSummary } from '../../core/services/farm-summary.service';

/** The server stops counting at 1,000 and answers 1001 for "more". */
export const JOBS_AHEAD_STOP = 1000;

/** The caller's place in the queue. The server counts single pictures (frames, tiles), not whole renders. */
export function aheadText(summary: FarmSummary): string {
  const ahead = summary.jobs_ahead;
  if (ahead === null || ahead === undefined) return 'Nothing of yours is waiting.';
  if (ahead > JOBS_AHEAD_STOP) return 'More than 1,000 pictures ahead of yours';
  if (ahead === 0) return 'Yours is next.';
  return `About ${ahead.toLocaleString('en-US')} ${ahead === 1 ? 'picture' : 'pictures'} ahead of yours`;
}

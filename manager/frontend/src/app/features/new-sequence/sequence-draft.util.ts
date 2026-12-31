// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { DRAFT_PREFIX } from '../../core/services/render-drafts.util';

/** What was entered for a sequence render, kept for this tab so a reload loses nothing. */
export interface SequenceKept {
  /** Who entered it; another user does not get it. */
  user: string | undefined;
  /** The address it was entered at: a "new version" of one shot, or ''. */
  from: string;
  values: Record<string, unknown>;
  shots: string[];
}

const key = (project: string) => `${DRAFT_PREFIX}sequence.${project}`;

/** What was kept for this start, once; `null` when there is nothing. */
export function takeKept(project: string, from: string, user: string | undefined): SequenceKept | null {
  try {
    const kept = JSON.parse(sessionStorage.getItem(key(project)) ?? 'null') as SequenceKept | null;
    sessionStorage.removeItem(key(project));
    return kept && kept.from === from && kept.user === user ? kept : null;
  } catch {
    return null;
  }
}

export function keep(project: string, kept: SequenceKept): void {
  try {
    sessionStorage.setItem(key(project), JSON.stringify(kept));
  } catch { /* no storage: a reload starts from the project's last values again */ }
}

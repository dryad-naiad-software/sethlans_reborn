// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** Unstarted renders are kept in the tab's storage under keys with this start. */
export const DRAFT_PREFIX = 'sethlans.new-';

/** At sign-out: what was entered is not for whoever signs in next. */
export function dropAllDrafts(): void {
  try {
    for (const key of Object.keys(sessionStorage)) {
      if (key.startsWith(DRAFT_PREFIX)) sessionStorage.removeItem(key);
    }
  } catch { /* no storage: nothing was kept */ }
}

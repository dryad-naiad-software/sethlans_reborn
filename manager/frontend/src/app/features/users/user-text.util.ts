// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { AccountSettings, UserRow } from '../../core/services/user-admin.service';

const BYTES_PER_GB = 1024 ** 3;

/** "4 people, 1 waiting." Who waits for an account is not one of the people yet. */
export function peopleSentence(rows: readonly UserRow[]): string {
  const waiting = rows.filter(row => row.state === 'pending').length;
  const people = rows.length - waiting;
  return `${people} ${people === 1 ? 'person' : 'people'}${waiting ? `, ${waiting} waiting` : ''}.`;
}

/** A size in GB with as many digits as it needs: "0", "0.35", "3.2", "12"; a little is never "0". */
export function gbText(bytes: number): string {
  const gb = bytes / BYTES_PER_GB;
  if (bytes > 0 && gb < 0.01) return 'under 0.01';
  return `${Number(gb.toFixed(gb < 1 ? 2 : gb < 100 ? 1 : 0))}`;
}

/** The scenes of a person beside what they may have: "12 of 50 GB"; `limit` null means there is no limit. */
export function scenesText(row: UserRow, limit: number | null): string {
  const used = gbText(row.scene_bytes);
  if (row.role === 'admin') return `${used} GB, no limit`;
  return limit === null ? `${used} GB` : `${used} of ${limit} GB`;
}

/** Whether people can sign up themselves, in one line. */
export function signUpText(settings: AccountSettings): string {
  if (!settings.signup_enabled) return 'People can sign up: off.';
  return settings.signup_needs_approval
    ? 'People can sign up: on, you accept them.'
    : 'People can sign up: on, nobody has to accept them.';
}

/** What happens to the projects of an account that is deleted. */
export function moveText(projects: number): string {
  if (projects === 0) return 'They have no projects.';
  return projects === 1 ? '1 project moves to you.' : `${projects} projects move to you.`;
}

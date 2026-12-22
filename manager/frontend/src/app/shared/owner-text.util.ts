// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/**
 * The text of the delete-project dialog. Only an admin sees the owner named (UR-WEB-6);
 * a person's text has no owner part.
 */
export function deleteProjectMessage(name: string, isAdmin: boolean, owner: string | null | undefined): string {
  const who = isAdmin && owner ? ` (owner: ${owner})` : '';
  return `Are you sure you want to delete "${name}"${who}? `
    + 'This will permanently remove the project, all assets, and all jobs.';
}

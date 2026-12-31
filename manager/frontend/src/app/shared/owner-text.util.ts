// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ConfirmDialogData } from './confirm-dialog.component';

/**
 * The question before a project is deleted, the same wherever it is asked. Only an admin sees
 * the owner named; a person's text has no owner part.
 */
export function deleteProjectDialog(
  project: { name: string; owner_username?: string | null }, isAdmin: boolean,
): ConfirmDialogData {
  const who = isAdmin && project.owner_username ? ` (owner: ${project.owner_username})` : '';
  return {
    title: 'Delete Project', confirmText: 'Delete',
    message: `Are you sure you want to delete "${project.name}"${who}? `
      + 'This will permanently remove the project, all assets, and all jobs.',
  };
}

// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { DeletePreview, SupportedVersion } from '../../core/services/supported-version.service';

const count = (n: number, one: string, many: string): string => `${n} ${n === 1 ? one : many}`;

/** What removing a version changes, in plain words. */
export function removeText(version: SupportedVersion, preview: DeletePreview): string {
  const next = preview.migration_target;
  const to = next ? `Blender ${next.series} (${next.resolved_version})` : 'another version';
  const projects = preview.affected_project_count;
  const renders = preview.affected_job_count;
  const lines = [projects
    ? `${count(projects, 'project moves', 'projects move')} to ${to}. Their pictures may look different, because Blender itself differs.`
    : 'No project uses it.'];
  if (renders) {
    lines.push(`${count(renders, 'render or piece was', 'renders and pieces were')} set to it and then ${renders === 1 ? 'follows its' : 'follow their'} project.`);
  }
  if (version.is_default && next) lines.push(`Blender ${next.series} becomes the default.`);
  return lines.join(' ');
}

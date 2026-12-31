// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** What a chosen file and a read scene suggest for the project. */

import { Project } from '../../core/services/project.service';
import { SceneInfo } from '../../core/services/scene-info.types';
import { SupportedVersion } from '../../core/services/supported-version.service';

/** The file's name without its ending, as a project name (at most 40 characters). */
export function nameFromFile(file: string): string {
  return file.replace(/\.(blend|zip)$/i, '').replace(/_+/g, ' ').trim().slice(0, 40).trim();
}

/** The farm's version of the series the scene was made with, when it is not the project's already. */
export function matchingVersion(
  scene: SceneInfo | null, project: Project, versions: readonly SupportedVersion[],
): number | null {
  const found = versions.find(v => v.series === scene?.saved_with);
  return found && found.id !== project.blender_version ? found.id : null;
}

/** A plain sentence when the project renders with another Blender than the scene was made with. */
export function versionSentence(
  scene: SceneInfo | null, project: Project | null, versions: readonly SupportedVersion[],
): string {
  const made = scene?.saved_with;
  const used = project?.blender_version_details?.series;
  if (!made || !used || made === used) return '';
  const has = versions.some(v => v.series === made);
  return has ? `The scene was made with Blender ${made}; it renders with ${used}.`
    : `The scene was made with Blender ${made}, which this farm does not have; it renders with ${used}.`;
}
